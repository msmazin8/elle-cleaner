# Elle Connect
Independent Telegram support desk for Elle Bots. No dependency on Elle Cleaner or third-party Python libraries.

## Railway
Use this branch `elle-connect`, root directory `/connect`, and Dockerfile `Dockerfile`. Run one replica, no public domain needed. Use the private Railway object bucket for SQLite snapshots (CONNECT_S3_BUCKET, CONNECT_S3_ENDPOINT, CONNECT_S3_REGION, CONNECT_S3_STYLE, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, REQUIRE_BUCKET=1). A persistent volume is an alternative if available. Never run more than one replica. Polling pauses if snapshot writes fail; a crash between Telegram delivery and snapshot can produce a duplicate on replay. Configure CONNECT_BOT_TOKEN directly in Railway Variables (never commit it), OWNER_ID (administrator Telegram numeric user ID), DATA_DIR=/data. The bot refuses tokens belonging to a different username. Do not start a second polling process using the same token. Review Railway charges before provisioning a service or volume.

## Operation
Owner first opens @ElleConnectBot and sends /start. Users open the bot, choose a category, and send a message or supported file. The owner replies to the ticket or copied message; responses are copied without forwarding attribution. Commands: /stats, /close TICKET, /block USER_ID, /unblock USER_ID. Users can choose /new or /cancel. User messages and files are shared with the owner, as disclosed in the welcome notice. The SQLite database stores routing IDs and status, not message contents. Telegram itself retains messages according to its settings. Keep database and token private. Rate limit: one message per three seconds. No channel posting or moderation permissions required.

## Tests
From the connect directory: python -m unittest discover -v
