"""The Telegram bot: gatekeeper, login links, API tokens, the agent kit, notifications.

app/main.py makes one call, `install_bot(app, settings)` (app/bot/setup.py).
This package module imports nothing on purpose: app/events.py and app/pages.py
read the bot's dictionaries (app/bot/i18n/), and an eager import of the setup
here would pull the handlers (which import app/events.py) into a cycle.
"""
