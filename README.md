# Voice Agent Bot

Telegram bot that lets you control [Claude Code](https://docs.anthropic.com/en/docs/claude-code) with voice messages. Send a voice note describing a coding task — the bot transcribes it locally with [faster-whisper](https://github.com/SYSTRAN/faster-whisper) and passes it to Claude Code CLI, which executes it in your repository. Text messages work too.

```
Voice / Text  →  Telegram Bot  →  faster-whisper (STT)  →  claude -p "task"  →  result back to chat
```

## Features

- **Voice-to-code** — describe tasks by voice, get code changes in your repo
- **Text input** — send text messages directly as Claude Code tasks
- **Local transcription** — faster-whisper runs on CPU, no external STT API needed
- **Per-user repo** — each user can set their own working repository
- **Access control** — restrict usage to specific Telegram user IDs
- **Configurable timeout** — long-running tasks are killed after a set duration

## Requirements

- Python 3.10+
- [Claude Code CLI](https://docs.anthropic.com/en/docs/claude-code) (`npm install -g @anthropic-ai/claude-code`)
- Telegram Bot Token (from [@BotFather](https://t.me/BotFather))

## Quick Start

```bash
git clone https://github.com/YOUR_USERNAME/voice-agent-bot.git
cd voice-agent-bot

# Run setup (creates venv, installs deps, generates .env)
chmod +x setup.sh
./setup.sh

# Edit .env with your tokens
nano .env

# Run
venv/bin/python bot.py
```

## Configuration

All settings are in `.env` (see `.env.example`):

| Variable | Required | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token from @BotFather |
| `ALLOWED_USER_IDS` | No | Comma-separated Telegram user IDs. Empty = open access |
| `DEFAULT_REPO_PATH` | No | Default working directory for Claude Code (default: `~`) |
| `WHISPER_MODEL` | No | Whisper model size (default: `small`) |
| `CLAUDE_BIN` | No | Path to Claude Code binary (default: `claude`) |
| `TASK_TIMEOUT` | No | Max task duration in seconds (default: `600`) |

### Whisper Models

| Model | RAM | Speed | Accuracy |
|---|---|---|---|
| `tiny` | ~1 GB | Fastest | Low |
| `base` | ~1 GB | Fast | Fair |
| `small` | ~2 GB | Moderate | Good |
| `medium` | ~5 GB | Slow | High |

`small` is the default — a good balance for Russian and English.

## Bot Commands

| Command | Description |
|---|---|
| `/start` | Show help |
| `/setrepo <path>` | Set working repository |
| `/repo` | Show current repository |
| `/status` | Check if bot is busy |

Voice messages are transcribed and sent to Claude Code. Plain text messages are sent directly.

## Running as a systemd Service

Edit `voice-agent-bot.service` — replace `YOUR_USERNAME` and paths to match your system, then:

```bash
sudo cp voice-agent-bot.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now voice-agent-bot

# View logs
sudo journalctl -fu voice-agent-bot
```

## How It Works

1. User sends a voice message (or text) to the Telegram bot
2. Voice is transcribed locally using faster-whisper (no data leaves your server)
3. The transcribed text is passed to `claude -p "<task>"` in the configured repo
4. Claude Code executes the task (writes code, runs commands, etc.)
5. The result is sent back to the Telegram chat

## License

MIT
