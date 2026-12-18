# Rolimons Ad Bot

Discord bot that reposts your Rolimons trade ad every ~15 minutes.

## Setup (one time)

1. **Create the Discord bot**
   - Go to https://discord.com/developers/applications → New Application.
   - Bot tab → Reset Token → copy it.
   - OAuth2 → URL Generator → tick `bot` and `applications.commands` → open the URL and add the bot to your server.
2. **Get your Rolimons cookie**
   - Log in to rolimons.com (verify your Roblox account if you haven't).
   - Press F12 → Application tab → Cookies → `https://www.rolimons.com` → copy the value of `_RoliVerification`.
   - Treat this like a password: anyone with it can post ads as you.
3. **Fill in `.env`**: copy `.env.example` to `.env` and fill in every value.

## Run

Double-click `run.bat` (keep the window open, the bot stops when you close it).

## Commands (only you can use them)

| Command | What it does |
|---|---|
| `/setad` | Opens a menu with your Rolimons inventory: pick up to 4 items to offer, pick request tags, optionally add specific items you want (**Request items…**), then **Save**. Max 4 request items + tags combined. |
| `/start` | Start auto-posting (posts immediately, then every interval) |
| `/stop` | Stop auto-posting |
| `/postnow` | Post once right now |
| `/status` | Show the ad and last post result |

Request tags: `any, demand, rares, robux, upgrade, downgrade, rap, wishlist, projecteds, adds`

## Notes

- Rolimons allows about one ad per 15 minutes; the bot never goes faster than that.
- Posting ads through the API isn't officially documented by Rolimons, so it could change or break. If `/postnow` shows an error, the cookie probably expired — grab a fresh one.
