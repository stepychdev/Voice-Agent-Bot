"""
Voice Agent Bot — Telegram bot that accepts voice messages,
transcribes them with faster-whisper, and dispatches tasks
to Claude Code CLI in a configured git repository.
"""

import asyncio
import html
import logging
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message
from dotenv import load_dotenv
from faster_whisper import WhisperModel

# ── Config ────────────────────────────────────────────────────────────
load_dotenv()

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_IDS: set[int] = {
    int(x.strip())
    for x in os.environ.get("ALLOWED_USER_IDS", "").split(",")
    if x.strip()
}
DEFAULT_REPO = os.environ.get("DEFAULT_REPO_PATH", os.path.expanduser("~"))
WHISPER_MODEL_NAME = os.environ.get("WHISPER_MODEL", "small")
CLAUDE_BIN = os.environ.get("CLAUDE_BIN", "claude")
TASK_TIMEOUT = int(os.environ.get("TASK_TIMEOUT", "600"))
PROGRESS_INTERVAL = int(os.environ.get("PROGRESS_INTERVAL", "10"))  # seconds between updates

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("voice-agent")

# ── Whisper ───────────────────────────────────────────────────────────
log.info(f"Loading Whisper model '{WHISPER_MODEL_NAME}' …")
whisper = WhisperModel(WHISPER_MODEL_NAME, device="cpu", compute_type="int8")
log.info("Whisper ready.")

# ── Per-user state ────────────────────────────────────────────────────
user_repos: dict[int, str] = {}       # user_id -> repo path
active_tasks: dict[int, bool] = {}    # user_id -> is_busy
user_has_history: dict[int, bool] = {}  # user_id -> has previous conversation

# ── Router ────────────────────────────────────────────────────────────
router = Router()


def is_allowed(user_id: int) -> bool:
    """Return True if user is in the allow-list (or list is empty = open)."""
    return not ALLOWED_IDS or user_id in ALLOWED_IDS


def get_repo(user_id: int) -> str:
    return user_repos.get(user_id, DEFAULT_REPO)


# ── /start ────────────────────────────────────────────────────────────
@router.message(Command("start"))
async def cmd_start(msg: Message) -> None:
    if not is_allowed(msg.from_user.id):
        return
    await msg.answer(
        "👋 <b>Voice Agent Bot</b>\n\n"
        "Отправь голосовое сообщение с описанием задачи — "
        "я транскрибирую его и передам Claude Code.\n\n"
        "Каждое следующее сообщение продолжает контекст предыдущего.\n\n"
        "Команды:\n"
        "/new — начать новый разговор (сбросить контекст)\n"
        "/setrepo &lt;path&gt; — указать рабочий репозиторий\n"
        "/repo — показать текущий репо\n"
        "/status — статус\n",
        parse_mode=ParseMode.HTML,
    )


# ── /setrepo ──────────────────────────────────────────────────────────
@router.message(Command("setrepo"))
async def cmd_setrepo(msg: Message) -> None:
    if not is_allowed(msg.from_user.id):
        return
    parts = msg.text.split(maxsplit=1)
    if len(parts) < 2:
        await msg.answer("Использование: /setrepo /path/to/repo")
        return
    repo_path = parts[1].strip()
    if not Path(repo_path).is_dir():
        await msg.answer(f"❌ Директория не найдена: <code>{html.escape(repo_path)}</code>",
                         parse_mode=ParseMode.HTML)
        return
    user_repos[msg.from_user.id] = repo_path
    await msg.answer(f"✅ Репозиторий: <code>{html.escape(repo_path)}</code>",
                     parse_mode=ParseMode.HTML)


# ── /new ──────────────────────────────────────────────────────────────
@router.message(Command("new"))
async def cmd_new(msg: Message) -> None:
    if not is_allowed(msg.from_user.id):
        return
    user_has_history[msg.from_user.id] = False
    await msg.answer("🆕 Контекст сброшен. Следующая задача начнётся с чистого листа.")


# ── /repo ─────────────────────────────────────────────────────────────
@router.message(Command("repo"))
async def cmd_repo(msg: Message) -> None:
    if not is_allowed(msg.from_user.id):
        return
    repo = get_repo(msg.from_user.id)
    await msg.answer(f"📂 Текущий репо: <code>{html.escape(repo)}</code>",
                     parse_mode=ParseMode.HTML)


# ── /status ───────────────────────────────────────────────────────────
@router.message(Command("status"))
async def cmd_status(msg: Message) -> None:
    if not is_allowed(msg.from_user.id):
        return
    busy = active_tasks.get(msg.from_user.id, False)
    status = "🔄 Задача выполняется…" if busy else "💤 Свободен, жду голосовое."
    await msg.answer(status)


# ── Voice handler ─────────────────────────────────────────────────────
@router.message(F.voice)
async def handle_voice(msg: Message, bot: Bot) -> None:
    user_id = msg.from_user.id
    if not is_allowed(user_id):
        return

    if active_tasks.get(user_id):
        await msg.answer("⏳ Предыдущая задача ещё выполняется. Дождись завершения.")
        return

    # 1. Download voice
    status_msg = await msg.answer("🎤 Скачиваю голосовое…")
    file = await bot.get_file(msg.voice.file_id)
    tmp = tempfile.NamedTemporaryFile(suffix=".ogg", delete=False)
    try:
        await bot.download_file(file.file_path, tmp.name)
        tmp.close()

        # 2. Transcribe
        await status_msg.edit_text("🧠 Транскрибирую…")
        loop = asyncio.get_event_loop()
        transcript = await loop.run_in_executor(None, transcribe, tmp.name)
    finally:
        os.unlink(tmp.name)

    if not transcript.strip():
        await status_msg.edit_text("❌ Не удалось распознать речь.")
        return

    await status_msg.edit_text(
        f"📝 <b>Задача:</b>\n<i>{html.escape(transcript)}</i>\n\n"
        f"🚀 Запускаю Claude Code…",
        parse_mode=ParseMode.HTML,
    )

    # 3. Run Claude Code
    repo = get_repo(user_id)
    task_header = f"📝 <b>Задача:</b>\n<i>{html.escape(transcript)}</i>\n\n"
    use_continue = user_has_history.get(user_id, False)
    active_tasks[user_id] = True
    try:
        result = await run_claude(transcript, repo, status_msg, task_header,
                                  continue_conversation=use_continue)
    finally:
        active_tasks[user_id] = False
        user_has_history[user_id] = True

    # 4. Report result
    await send_final_result(status_msg, task_header, result)


# ── Text message as task ──────────────────────────────────────────────
@router.message(F.text & ~F.text.startswith("/"))
async def handle_text(msg: Message) -> None:
    user_id = msg.from_user.id
    if not is_allowed(user_id):
        return

    if active_tasks.get(user_id):
        await msg.answer("⏳ Предыдущая задача ещё выполняется.")
        return

    transcript = msg.text.strip()
    task_header = f"📝 <b>Задача:</b>\n<i>{html.escape(transcript)}</i>\n\n"
    status_msg = await msg.answer("🚀 Запускаю Claude Code…")

    repo = get_repo(user_id)
    use_continue = user_has_history.get(user_id, False)
    active_tasks[user_id] = True
    try:
        result = await run_claude(transcript, repo, status_msg, task_header,
                                  continue_conversation=use_continue)
    finally:
        active_tasks[user_id] = False
        user_has_history[user_id] = True

    await send_final_result(status_msg, task_header, result)


# ── Helpers ───────────────────────────────────────────────────────────

def transcribe(audio_path: str) -> str:
    """Transcribe audio file with faster-whisper."""
    segments, info = whisper.transcribe(audio_path, beam_size=5)
    log.info(f"Detected language: {info.language} (prob={info.language_probability:.2f})")
    text = " ".join(seg.text.strip() for seg in segments)
    log.info(f"Transcript ({len(text)} chars): {text[:120]}…")
    return text


async def send_final_result(status_msg: Message, header: str, result: dict) -> None:
    """Send the final task result to Telegram."""
    if result["success"]:
        body = f"✅ <b>Готово!</b>\n\n<pre>{html.escape(truncate(result['output'], 3400))}</pre>"
    else:
        body = f"❌ <b>Ошибка</b>\n\n<pre>{html.escape(truncate(result['output'], 3400))}</pre>"

    response = header + body
    if len(response) > 4096:
        response = response[:4090] + "…</pre>"

    await status_msg.edit_text(response, parse_mode=ParseMode.HTML)


async def _update_progress(status_msg: Message, header: str, output: str, elapsed: int) -> None:
    """Edit the Telegram message with current progress (best-effort)."""
    minutes, secs = divmod(elapsed, 60)
    time_str = f"{minutes}м {secs}с" if minutes else f"{secs}с"
    tail = truncate(output.strip(), 3200)
    text = (
        f"{header}"
        f"🔄 <b>Выполняю…</b> ({time_str})\n\n"
        f"<pre>{html.escape(tail)}</pre>"
    )
    if len(text) > 4096:
        text = text[:4090] + "…</pre>"
    try:
        await status_msg.edit_text(text, parse_mode=ParseMode.HTML)
    except Exception as e:
        log.debug(f"Progress update skipped: {e}")


async def run_claude(task: str, repo_path: str,
                     status_msg: Message | None = None,
                     task_header: str = "",
                     continue_conversation: bool = False) -> dict:
    """Run claude -p '<task>' in the given repo directory with live progress."""
    mode = "continue" if continue_conversation else "new"
    log.info(f"Claude task ({mode}) in {repo_path}: {task[:100]}…")

    cmd = [
        CLAUDE_BIN,
        "-p", task,
        "--output-format", "text",
    ]
    if continue_conversation:
        cmd.append("--continue")

    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=repo_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env={**os.environ, "CLAUDE_CODE_ENTRYPOINT": "voice-agent-bot"},
        )

        chunks: list[str] = []
        last_update = time.monotonic()
        start_time = time.monotonic()

        async def read_stream():
            nonlocal last_update
            assert proc.stdout
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                chunks.append(line.decode("utf-8", errors="replace"))
                now = time.monotonic()
                if status_msg and (now - last_update) >= PROGRESS_INTERVAL:
                    last_update = now
                    elapsed = int(now - start_time)
                    await _update_progress(
                        status_msg, task_header,
                        "".join(chunks), elapsed,
                    )

        try:
            await asyncio.wait_for(read_stream(), timeout=TASK_TIMEOUT)
            await proc.wait()
        except asyncio.TimeoutError:
            proc.kill()
            return {
                "success": False,
                "output": f"Таймаут ({TASK_TIMEOUT}с). Задача прервана.\n\n"
                          + "".join(chunks),
            }

        output = "".join(chunks)
        success = proc.returncode == 0

        log.info(f"Claude finished: rc={proc.returncode}, output={len(output)} chars")
        return {"success": success, "output": output}

    except FileNotFoundError:
        return {
            "success": False,
            "output": f"Claude CLI не найден: {CLAUDE_BIN}\n"
                      f"Установи: npm install -g @anthropic-ai/claude-code",
        }
    except Exception as e:
        return {"success": False, "output": f"Ошибка: {e}"}


def truncate(text: str, max_len: int) -> str:
    """Truncate text, keeping the tail (most useful output)."""
    if len(text) <= max_len:
        return text
    return "…" + text[-(max_len - 1):]


# ── Main ──────────────────────────────────────────────────────────────
async def main() -> None:
    bot = Bot(token=BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)

    log.info("Bot starting…")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
