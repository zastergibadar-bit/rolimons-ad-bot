"""Discord bot that reposts your Rolimons trade ad on a timer."""

import json
import os
import sys
import time
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

load_dotenv()
# The Windows console can't print emoji by default; don't let that crash the bot.
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

DISCORD_TOKEN = os.environ["DISCORD_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
ROBLOX_USER_ID = int(os.environ["ROBLOX_USER_ID"])
ROLI_VERIFICATION = os.environ["ROLI_VERIFICATION"]
LOG_CHANNEL_ID = int(os.environ.get("LOG_CHANNEL_ID") or 0)
# Rolimons only accepts one ad roughly every 15 minutes; never go below that.
INTERVAL_MINUTES = max(15, int(os.environ.get("INTERVAL_MINUTES") or 16))

CREATE_AD_URL = "https://api.rolimons.com/tradeads/v1/createad"
ITEM_DETAILS_URL = "https://api.rolimons.com/items/v2/itemdetails"
PLAYER_ASSETS_URL = "https://api.rolimons.com/players/v1/playerassets/{}"
VALID_TAGS = ["any", "demand", "rares", "robux", "upgrade", "downgrade", "rap", "wishlist", "projecteds", "adds"]
PAGE_SIZE = 25  # Discord's max options per select menu
AD_FILE = Path(__file__).with_name("ad.json")

item_cache: dict[str, list] = {}
item_cache_time = 0.0


def load_ad() -> dict | None:
    if AD_FILE.exists():
        return json.loads(AD_FILE.read_text())
    return None


def save_ad(ad: dict) -> None:
    AD_FILE.write_text(json.dumps(ad, indent=2))


async def get_items(session: aiohttp.ClientSession) -> dict[str, list]:
    """Rolimons item list: {id: [name, acronym, rap, value, ...]}, cached for an hour."""
    global item_cache, item_cache_time
    if not item_cache or time.time() - item_cache_time > 3600:
        async with session.get(ITEM_DETAILS_URL) as resp:
            resp.raise_for_status()
            item_cache = (await resp.json())["items"]
            item_cache_time = time.time()
    return item_cache


def item_value(details: list) -> int:
    """Rolimons value, falling back to RAP-based default value when the item has no set value."""
    return details[3] if details[3] != -1 else details[4]


async def get_inventory(session: aiohttp.ClientSession) -> list[tuple[int, list, bool, int]]:
    """Your tradable limiteds, one entry per copy, as (item_id, details, on_hold, uaid), highest value first."""
    async with session.get(PLAYER_ASSETS_URL.format(ROBLOX_USER_ID)) as resp:
        resp.raise_for_status()
        data = await resp.json()
    if not data.get("success"):
        raise RuntimeError("Rolimons couldn't load your inventory (is it private?)")
    items = await get_items(session)
    holds = set(data.get("holds") or [])
    inv = [
        (int(item_id), items[item_id], uaid in holds, uaid)
        for item_id, uaids in data["playerAssets"].items()
        if item_id in items
        for uaid in uaids
    ]
    return sorted(inv, key=lambda x: item_value(x[1]), reverse=True)


async def resolve_items(session: aiohttp.ClientSession, text: str) -> list[int]:
    """Turn 'Valk, 1365767, DSF' into item ids. Accepts ids, acronyms or exact names."""
    if not text.strip():
        return []
    items = await get_items(session)
    ids = []
    for part in (p.strip() for p in text.split(",")):
        if part.isdigit() and part in items:
            ids.append(int(part))
            continue
        match = next(
            (int(i) for i, d in items.items()
             if d[0].lower() == part.lower() or (d[1] and d[1].lower() == part.lower())),
            None,
        )
        if match is None:
            raise ValueError(f"Unknown item: `{part}` (use the item id, acronym, or exact name)")
        ids.append(match)
    return ids


async def post_ad(session: aiohttp.ClientSession, ad: dict) -> tuple[bool, str]:
    payload = {
        "player_id": ROBLOX_USER_ID,
        "offer_item_ids": ad["offer"],
        "request_item_ids": ad["request_items"],
        "request_tags": ad["request_tags"],
    }
    async with session.post(
        CREATE_AD_URL,
        json=payload,
        cookies={"_RoliVerification": ROLI_VERIFICATION},
    ) as resp:
        body = await resp.text()
        return resp.status in (200, 201), f"{resp.status}: {body[:300]}"


class AdBot(discord.Client):
    def __init__(self):
        super().__init__(intents=discord.Intents.default())
        self.tree = app_commands.CommandTree(self)
        self.session: aiohttp.ClientSession | None = None
        self.last_result = "never posted"

    async def setup_hook(self):
        self.session = aiohttp.ClientSession(headers={"User-Agent": "rolimons-ad-bot"})
        self.poster.change_interval(minutes=INTERVAL_MINUTES)
        await self.tree.sync()

    async def close(self):
        if self.session:
            await self.session.close()
        await super().close()

    async def log(self, msg: str):
        print(msg)
        if LOG_CHANNEL_ID and (channel := self.get_channel(LOG_CHANNEL_ID)):
            await channel.send(msg)

    async def post_once(self) -> str:
        ad = load_ad()
        if not ad:
            return "No ad set. Use /setad first."
        ok, detail = await post_ad(self.session, ad)
        stamp = time.strftime("%H:%M:%S")
        self.last_result = f"{'✅' if ok else '❌'} {stamp} — {detail}"
        return self.last_result

    @tasks.loop(minutes=16)
    async def poster(self):
        await self.log(f"Auto-post: {await self.post_once()}")


bot = AdBot()


def owner_only():
    return app_commands.check(lambda i: i.user.id == OWNER_ID)


class RequestItemsModal(discord.ui.Modal, title="Items you want"):
    items_input = discord.ui.TextInput(
        label="Item names, acronyms or ids (comma separated)",
        placeholder="e.g. Valk, DSF, 1365767",
        required=False,
        max_length=400,
    )

    def __init__(self, builder: "AdBuilder"):
        super().__init__()
        self.builder = builder
        self.items_input.default = ", ".join(builder.items[str(i)][0] for i in builder.request_items)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            self.builder.request_items = await resolve_items(bot.session, self.items_input.value)
            self.builder.warning = ""
        except ValueError as e:
            self.builder.warning = str(e)
        await self.builder.refresh(interaction)


class AdBuilder(discord.ui.View):
    """Interactive ad editor: pick offer items from your inventory and request tags/items."""

    def __init__(self, inventory: list, items: dict, current: dict | None):
        super().__init__(timeout=600)
        self.inventory = inventory
        self.items = items
        self.page = 0
        current = current or {}
        # self.offer holds uaids (specific copies) so the same item can be offered more than once.
        self.uaid_item = {u: i for i, _, _, u in inventory}
        copies: dict[int, list[int]] = {}
        for i, _, _, u in inventory:
            copies.setdefault(i, []).append(u)
        self.copy_label = {u: f" (copy {n + 1})" if len(us) > 1 else "" for us in copies.values() for n, u in enumerate(us)}
        self.offer = [copies[i].pop(0) for i in current.get("offer", []) if copies.get(i)]
        self.tags = list(current.get("request_tags", []))
        self.request_items = list(current.get("request_items", []))
        self.warning = ""
        self.build()

    @property
    def pages(self) -> int:
        return max(1, -(-len(self.inventory) // PAGE_SIZE))

    def name(self, item_id: int) -> str:
        return self.items[str(item_id)][0]

    def content(self) -> str:
        offer = ", ".join(self.name(self.uaid_item[u]) for u in self.offer) or "*nothing yet*"
        request = [self.name(i) for i in self.request_items] + [f"`{t}`" for t in self.tags]
        lines = [
            "**Build your trade ad**",
            f"**Offer** ({len(self.offer)}/4): {offer}",
            f"**Request** ({len(request)}/4): {', '.join(request) or '*nothing yet*'}",
        ]
        if self.pages > 1:
            lines.append(f"-# Inventory page {self.page + 1}/{self.pages}")
        if self.warning:
            lines.append(f"⚠️ {self.warning}")
        return "\n".join(lines)

    def build(self):
        self.clear_items()
        page_items = self.inventory[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]

        offer_select = discord.ui.Select(
            placeholder="Pick up to 4 items to offer",
            min_values=0,
            max_values=min(4, len(page_items)),
            options=[
                discord.SelectOption(
                    label=(d[0] + self.copy_label[u])[:100],
                    value=str(u),
                    description=f"Value {item_value(d):,} · RAP {d[2]:,}" + (" · ON HOLD" if held else ""),
                    default=u in self.offer,
                )
                for _, d, held, u in page_items
            ],
            row=0,
        )
        offer_select.callback = self.on_offer
        self.add_item(offer_select)

        tag_select = discord.ui.Select(
            placeholder="Pick request tags",
            min_values=0,
            max_values=4,
            options=[discord.SelectOption(label=t, value=t, default=t in self.tags) for t in VALID_TAGS],
            row=1,
        )
        tag_select.callback = self.on_tags
        self.add_item(tag_select)

        buttons = []
        if self.pages > 1:
            buttons += [("◀", discord.ButtonStyle.secondary, self.on_prev, self.page == 0),
                        ("▶", discord.ButtonStyle.secondary, self.on_next, self.page >= self.pages - 1)]
        buttons += [("Request items…", discord.ButtonStyle.primary, self.on_request_items, False),
                    ("Save", discord.ButtonStyle.success, self.on_save, False),
                    ("Cancel", discord.ButtonStyle.danger, self.on_cancel, False)]
        for label, style, cb, disabled in buttons:
            button = discord.ui.Button(label=label, style=style, disabled=disabled, row=2)
            button.callback = cb
            self.add_item(button)

    async def refresh(self, interaction: discord.Interaction):
        self.build()
        await interaction.response.edit_message(content=self.content(), view=self)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == OWNER_ID

    async def on_offer(self, interaction: discord.Interaction):
        page_uaids = {u for _, _, _, u in self.inventory[self.page * PAGE_SIZE:(self.page + 1) * PAGE_SIZE]}
        picked = [int(v) for v in interaction.data["values"]]
        combined = [u for u in self.offer if u not in page_uaids] + picked
        if len(combined) > 4:
            self.warning = "You can offer at most 4 items. Unpick something first."
        else:
            self.offer, self.warning = combined, ""
        await self.refresh(interaction)

    async def on_tags(self, interaction: discord.Interaction):
        self.tags = list(interaction.data["values"])
        self.warning = ""
        await self.refresh(interaction)

    async def on_prev(self, interaction: discord.Interaction):
        self.page -= 1
        await self.refresh(interaction)

    async def on_next(self, interaction: discord.Interaction):
        self.page += 1
        await self.refresh(interaction)

    async def on_request_items(self, interaction: discord.Interaction):
        await interaction.response.send_modal(RequestItemsModal(self))

    async def on_save(self, interaction: discord.Interaction):
        n_request = len(self.request_items) + len(self.tags)
        if not 1 <= len(self.offer) <= 4:
            self.warning = "Pick 1–4 items to offer."
        elif not 1 <= n_request <= 4:
            self.warning = f"Request needs 1–4 entries (items + tags combined), you have {n_request}."
        else:
            offer_ids = [self.uaid_item[u] for u in self.offer]
            save_ad({"offer": offer_ids, "request_items": self.request_items, "request_tags": self.tags})
            self.stop()
            content = self.content().replace("**Build your trade ad**", "✅ **Ad saved!** Use /postnow or /start.")
            return await interaction.response.edit_message(content=content, view=None)
        await self.refresh(interaction)

    async def on_cancel(self, interaction: discord.Interaction):
        self.stop()
        await interaction.response.edit_message(content="Cancelled, your saved ad wasn't changed.", view=None)


@bot.tree.command(description="Pick your trade ad from your Rolimons inventory")
@owner_only()
async def setad(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        inventory = await get_inventory(bot.session)
    except Exception as e:
        return await interaction.followup.send(f"Couldn't load your inventory: {e}")
    if not inventory:
        return await interaction.followup.send("Rolimons shows no limiteds in your inventory.")
    view = AdBuilder(inventory, await get_items(bot.session), load_ad())
    await interaction.followup.send(view.content(), view=view)


@bot.tree.command(description="Start auto-posting the ad")
@owner_only()
async def start(interaction: discord.Interaction):
    if bot.poster.is_running():
        return await interaction.response.send_message("Already running.", ephemeral=True)
    bot.poster.start()
    await interaction.response.send_message(f"Started — posting every {INTERVAL_MINUTES} min.", ephemeral=True)


@bot.tree.command(description="Stop auto-posting")
@owner_only()
async def stop(interaction: discord.Interaction):
    bot.poster.cancel()
    await interaction.response.send_message("Stopped.", ephemeral=True)


@bot.tree.command(description="Post the ad once right now")
@owner_only()
async def postnow(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await bot.post_once())


@bot.tree.command(description="Show the current ad and bot status")
@owner_only()
async def status(interaction: discord.Interaction):
    ad = load_ad()
    running = "running" if bot.poster.is_running() else "stopped"
    await interaction.response.send_message(
        f"Auto-post: **{running}** (every {INTERVAL_MINUTES} min)\nAd: `{ad}`\nLast result: {bot.last_result}",
        ephemeral=True,
    )


@bot.tree.error
async def on_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    msg = "Only the bot owner can use this." if isinstance(error, app_commands.CheckFailure) else f"Error: {error}"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} - slash commands synced. Leave this window open.")


bot.run(DISCORD_TOKEN)
