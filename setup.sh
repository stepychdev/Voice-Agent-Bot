#!/bin/bash
set -e

cd "$(dirname "$0")"

echo "=== Voice Agent Bot Setup ==="

# 1. Python venv
if [ ! -d venv ]; then
    echo "→ Creating Python venv…"
    python3 -m venv venv
fi

echo "→ Installing Python deps…"
venv/bin/pip install -q -r requirements.txt

# 2. Check .env
if [ ! -f .env ]; then
    cp .env.example .env
    echo ""
    echo "⚠  Created .env from template. Please edit it:"
    echo "   nano $(pwd)/.env"
    echo ""
    echo "   Required:"
    echo "   - TELEGRAM_BOT_TOKEN  (from @BotFather)"
    echo "   - ALLOWED_USER_IDS    (your Telegram ID, get from @userinfobot)"
    echo ""
    exit 1
fi

# 3. Check claude
if ! command -v claude &>/dev/null; then
    echo "⚠  Claude Code CLI not found. Install:"
    echo "   npm install -g @anthropic-ai/claude-code"
    exit 1
fi

echo "→ Claude CLI: $(claude --version)"

# 4. Test run
echo ""
echo "=== Setup complete ==="
echo ""
echo "To run manually:"
echo "  cd $(pwd) && venv/bin/python bot.py"
echo ""
echo "To install as systemd service:"
echo "  sudo cp voice-agent-bot.service /etc/systemd/system/"
echo "  sudo systemctl daemon-reload"
echo "  sudo systemctl enable --now voice-agent-bot"
echo "  sudo journalctl -fu voice-agent-bot"
