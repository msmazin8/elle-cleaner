"""Local first-run helper. Prints numeric IDs, never message bodies."""
import asyncio
import os
from pathlib import Path
from dotenv import load_dotenv
from telethon import TelegramClient, events

BASE = Path(__file__).resolve().parent
load_dotenv(BASE / '.env')
DATA = Path(os.getenv('DATA_DIR') or os.getenv('RAILWAY_VOLUME_MOUNT_PATH') or str(BASE))
DATA.mkdir(parents=True, exist_ok=True)

async def run():
    token = os.environ['BOT_TOKEN'].strip()
    client = TelegramClient(str(DATA / 'bot_session'), int(os.environ['API_ID']), os.environ['API_HASH'].strip())
    @client.on(events.NewMessage(incoming=True))
    async def incoming(event):
        if event.is_private and (event.raw_text or '').strip() == '/myid':
            print(f'OWNER_ID candidate: {event.sender_id}', flush=True)
            await event.reply(f'Your own Telegram ID: {event.sender_id}', parse_mode=None)
        elif event.is_channel and not event.is_group:
            print(f'CHANNEL_ID candidate: {event.chat_id}', flush=True)
    await client.start(bot_token=token)
    me = await client.get_me()
    if not me.bot or me.id != int(token.split(':')[0]):
        await client.disconnect()
        raise SystemExit('Session identity mismatch.')
    print('Send /myid from your personal account to your bot, then publish a test post in your channel. Ctrl+C to finish.', flush=True)
    await client.run_until_disconnected()

if __name__ == '__main__':
    asyncio.run(run())
