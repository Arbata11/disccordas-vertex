import asyncio
import logging
import random
import sqlite3
import time
from dataclasses import dataclass
from typing import Dict, Optional, List

import discord
from discord import app_commands

# ======================
# ĮKLIJUOK TOKENĄ ČIA:
TOKEN = "MTQwNDk1MTA3Nzg4MjY5NTcxMQ.GTdBeH.4flXmL6vWBFtEj71ZIGM_i1DPanJ4auu2xSgwg"
# ======================

GUILD_ID = 1342615254642724975

# Atsiliepimai
FEEDBACK_CHANNEL_ID = 1342615255297032289
FEEDBACK_CHANNEL_LINK = "https://canary.discord.com/channels/1342615254642724975/1342615255297032289"

# Žaidimų kanalas (apačioje visada rodys žaidimų sąrašą)
GAMES_CHANNEL_ID = 1461872738774810786

# /pirko rolė
BUYER_ROLE_ID = 1461867355712913472

# Banko info /pirkti
BANK_IBAN = "LT947300010179995250"
BANK_NAME = "Rojus Vileikis"

# Casino DB
DB_FILE = "casino.db"
START_BALANCE = 500
DAILY_AMOUNT = 300
DAILY_COOLDOWN_SECONDS = 24 * 60 * 60

ROULETTE_PAYOUT = {"red": 2, "black": 2, "green": 14}
SLOTS_SYMBOLS = ["🍒", "🍋", "🍇", "⭐", "🔔"]
SLOTS_PAYOUT = {"triple": 6, "double": 2}

logging.basicConfig(level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s")
log = logging.getLogger("arbata-bot")


def now_ts() -> int:
    return int(time.time())


def coins(n: int) -> str:
    return f"🪙 {n}"


def is_admin_or_owner(interaction: discord.Interaction) -> bool:
    if interaction.guild is None:
        return False
    if interaction.user.id == interaction.guild.owner_id:
        return True
    if isinstance(interaction.user, discord.Member):
        return interaction.user.guild_permissions.administrator
    return False


def parse_bet(amount: int) -> int:
    if amount <= 0:
        raise ValueError("Suma turi būti > 0")
    return amount


# ----------------- DB -----------------
def db_connect():
    return sqlite3.connect(DB_FILE)


def db_init():
    with db_connect() as con:
        cur = con.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                balance INTEGER NOT NULL,
                last_daily INTEGER NOT NULL
            )
            """
        )
        con.commit()


def ensure_user(user_id: int):
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        if not cur.fetchone():
            cur.execute(
                "INSERT INTO users (user_id, balance, last_daily) VALUES (?, ?, ?)",
                (user_id, START_BALANCE, 0),
            )
            con.commit()


def get_balance(user_id: int) -> int:
    ensure_user(user_id)
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("SELECT balance FROM users WHERE user_id = ?", (user_id,))
        return int(cur.fetchone()[0])


def set_balance(user_id: int, new_balance: int):
    ensure_user(user_id)
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("UPDATE users SET balance = ? WHERE user_id = ?", (new_balance, user_id))
        con.commit()


def add_balance(user_id: int, delta: int) -> int:
    bal = get_balance(user_id)
    bal2 = max(0, bal + delta)
    set_balance(user_id, bal2)
    return bal2


def get_last_daily(user_id: int) -> int:
    ensure_user(user_id)
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("SELECT last_daily FROM users WHERE user_id = ?", (user_id,))
        return int(cur.fetchone()[0])


def set_last_daily(user_id: int, ts: int):
    ensure_user(user_id)
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("UPDATE users SET last_daily = ? WHERE user_id = ?", (ts, user_id))
        con.commit()


# ----------------- Embeds / Views -----------------
def counter_embed(count: int) -> discord.Embed:
    return discord.Embed(
        title="Atsiliepimų Skaičius",
        description=f"Šiuo metu turime **{count}** atsiliepimų!",
        color=0x2ecc71,
    )


def request_embed() -> discord.Embed:
    return discord.Embed(
        title="📝 Palik atsiliepimą",
        description=(
            "**Ar gerai tave aptarnavo?**\n\n"
            f"👇 Parašyk atsiliepimą čia:\n{FEEDBACK_CHANNEL_LINK}\n\n"
            "Pvz: kas buvo gerai / ką galim pagerinti ⭐"
        ),
        color=0x3498db,
    )


def purchase_embed() -> discord.Embed:
    return discord.Embed(
        title="💳 Pirkimas (mokėjimas banku)",
        description=(
            "**Mokėjimo būdas:** tik banku\n\n"
            f"**Banko sąskaita (IBAN):** `{BANK_IBAN}`\n"
            f"**Vardas Pavardė:** {BANK_NAME}\n\n"
            "📝 **Svarbu:** į mokėjimo paskirtį įrašyk savo **Discord vardą** ir ką perki."
        ),
        color=0xF1C40F,
    )


def games_embed() -> discord.Embed:
    return discord.Embed(
        title="🎮 Žaidimai (komandos)",
        description=(
            "**🎰 Casino:** `/bal` `/daily` `/roulette` `/slots` `/blackjack`\n"
            "**🤝 Su kitais:** `/duel_rps @user suma` `/coinflip_duel @user suma`\n"
        ),
        color=0x9B59B6,
    )


class FeedbackView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="🔗 Eiti į atsiliepimų kanalą", url=FEEDBACK_CHANNEL_LINK))


# ----------------- Locks -----------------
_user_locks: Dict[int, asyncio.Lock] = {}


def lock_for(user_id: int) -> asyncio.Lock:
    if user_id not in _user_locks:
        _user_locks[user_id] = asyncio.Lock()
    return _user_locks[user_id]


# ----------------- Blackjack -----------------
def bj_value(cards: List[int]) -> int:
    vals = []
    for c in cards:
        if c == 1:
            vals.append(11)
        elif c >= 10:
            vals.append(10)
        else:
            vals.append(c)
    total = sum(vals)
    aces = sum(1 for c in cards if c == 1)
    while total > 21 and aces > 0:
        total -= 10
        aces -= 1
    return total


def card_str(c: int) -> str:
    if c == 1:
        return "A"
    if c == 11:
        return "J"
    if c == 12:
        return "Q"
    if c == 13:
        return "K"
    return str(c)


def cards_str(cards: List[int]) -> str:
    return " ".join(card_str(c) for c in cards)


@dataclass
class BJState:
    uid: int
    bet: int
    player: List[int]
    dealer: List[int]
    done: bool = False


_bj_games: Dict[int, BJState] = {}


class BlackjackView(discord.ui.View):
    def __init__(self, uid: int):
        super().__init__(timeout=120)
        self.uid = uid

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.uid:
            await interaction.response.send_message("❌ Čia ne tavo blackjack.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        state = _bj_games.get(self.uid)
        if not state or state.done:
            await interaction.response.send_message("Žaidimas baigtas.", ephemeral=True)
            return

        state.player.append(random.randint(1, 13))
        p = bj_value(state.player)

        if p > 21:
            state.done = True
            _bj_games.pop(self.uid, None)
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**) — **BUST** ❌\n"
                    f"Pralaimėjai **{coins(state.bet)}**"
                ),
                view=None,
            )
            return

        await interaction.response.edit_message(
            content=f"🃏 **Blackjack**\nTavo: {cards_str(state.player)} (**{p}**)\nDealerio: {card_str(state.dealer[0])} ?",
            view=self,
        )

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.success)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        state = _bj_games.get(self.uid)
        if not state or state.done:
            await interaction.response.send_message("Žaidimas baigtas.", ephemeral=True)
            return

        while bj_value(state.dealer) < 17:
            state.dealer.append(random.randint(1, 13))

        p = bj_value(state.player)
        d = bj_value(state.dealer)
        state.done = True
        _bj_games.pop(self.uid, None)

        if d > 21 or p > d:
            win = state.bet * 2
            add_balance(self.uid, win)
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**)\n"
                    f"Dealerio: {cards_str(state.dealer)} (**{d}**)\n"
                    f"✅ Laimėjai **{coins(win - state.bet)}**"
                ),
                view=None,
            )
        elif p == d:
            add_balance(self.uid, state.bet)
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**)\n"
                    f"Dealerio: {cards_str(state.dealer)} (**{d}**)\n"
                    f"🤝 Lygiosios. Grąžinta **{coins(state.bet)}**"
                ),
                view=None,
            )
        else:
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**)\n"
                    f"Dealerio: {cards_str(state.dealer)} (**{d}**)\n"
                    f"❌ Pralaimėjai **{coins(state.bet)}**"
                ),
                view=None,
            )

    async def on_timeout(self):
        state = _bj_games.pop(self.uid, None)
        if state and not state.done:
            add_balance(self.uid, state.bet)


# ----------------- Client (apačios žinutės) -----------------
class MyClient(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

        self.feedback_counter_message_id: Optional[int] = None
        self.games_list_message_id: Optional[int] = None
        self._feedback_updating = False
        self._games_updating = False

    async def setup_hook(self):
        db_init()
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)
        log.info("✅ Slash komandos susyncintos į serverį.")

    async def _get_text_channel(self, channel_id: int) -> discord.TextChannel:
        ch = self.get_channel(channel_id) or await self.fetch_channel(channel_id)
        if not isinstance(ch, discord.TextChannel):
            raise RuntimeError("Channel nėra text.")
        return ch

    async def update_feedback_counter_bottom(self):
        if self._feedback_updating:
            return
        self._feedback_updating = True
        try:
            channel = await self._get_text_channel(FEEDBACK_CHANNEL_ID)
            total = 0
            async for msg in channel.history(limit=None):
                if msg.author.bot:
                    continue
                if self.feedback_counter_message_id and msg.id == self.feedback_counter_message_id:
                    continue
                total += 1

            if self.feedback_counter_message_id:
                try:
                    old = await channel.fetch_message(self.feedback_counter_message_id)
                    await old.delete()
                except discord.NotFound:
                    pass

            new_msg = await channel.send(embed=counter_embed(total))
            self.feedback_counter_message_id = new_msg.id
        finally:
            self._feedback_updating = False

    async def update_games_list_bottom(self):
        if self._games_updating:
            return
        self._games_updating = True
        try:
            channel = await self._get_text_channel(GAMES_CHANNEL_ID)
            if self.games_list_message_id:
                try:
                    old = await channel.fetch_message(self.games_list_message_id)
                    await old.delete()
                except discord.NotFound:
                    pass
            new_msg = await channel.send(embed=games_embed())
            self.games_list_message_id = new_msg.id
        finally:
            self._games_updating = False


client = MyClient()


# ----------------- Commands -----------------
@client.tree.command(name="pirkti", description="Parodo mokėjimo informaciją (banku)")
async def pirkti(interaction: discord.Interaction):
    await interaction.response.send_message(embed=purchase_embed())


@client.tree.command(name="pirko", description="Patvirtina pirkimą ir uždeda Pirkėjas rolę (adminams)")
@app_commands.describe(vartotojas="Kam uždėti Pirkėjas rolę")
async def pirko(interaction: discord.Interaction, vartotojas: discord.Member):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik admin/owner.", ephemeral=True)
        return
    role = interaction.guild.get_role(BUYER_ROLE_ID) if interaction.guild else None
    if role is None:
        await interaction.response.send_message(f"❌ Nerandu rolės ID: {BUYER_ROLE_ID}", ephemeral=True)
        return
    try:
        await vartotojas.add_roles(role, reason=f"Pirkimas patvirtintas: {interaction.user}")
        await interaction.response.send_message(f"✅ {vartotojas.mention} uždėta rolė **{role.name}**.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message("❌ Botui trūksta teisių uždėti roles.", ephemeral=True)


@client.tree.command(name="atsiliepimas", description="Įmeta atsiliepimo kvietimą (tik adminams)")
async def atsiliepimas(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik admin/owner.", ephemeral=True)
        return
    await interaction.channel.send(embed=request_embed(), view=FeedbackView())
    await interaction.response.send_message("✅ Įmesta.", ephemeral=True)


@client.tree.command(name="init_skaicius", description="Atnaujina atsiliepimų skaitliuką (apačioje)")
async def init_skaicius(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik admin/owner.", ephemeral=True)
        return
    await interaction.response.send_message("✅ Atnaujinu...", ephemeral=True)
    await client.update_feedback_counter_bottom()


@client.tree.command(name="init_zaidimai", description="Atnaujina žaidimų sąrašą (apačioje)")
async def init_zaidimai(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik admin/owner.", ephemeral=True)
        return
    await interaction.response.send_message("✅ Atnaujinu...", ephemeral=True)
    await client.update_games_list_bottom()


@client.tree.command(name="bal", description="Parodo tavo coin balansą")
async def bal(interaction: discord.Interaction):
    await interaction.response.send_message(f"Tavo balansas: **{coins(get_balance(interaction.user.id))}**", ephemeral=True)


@client.tree.command(name="daily", description="Pasiimk daily (1x/24h)")
async def daily(interaction: discord.Interaction):
    uid = interaction.user.id
    async with lock_for(uid):
        last = get_last_daily(uid)
        t = now_ts()
        if t - last < DAILY_COOLDOWN_SECONDS:
            left = DAILY_COOLDOWN_SECONDS - (t - last)
            await interaction.response.send_message(f"⏳ Bandyk po {left//3600}h {(left%3600)//60}m.", ephemeral=True)
            return
        set_last_daily(uid, t)
        nb = add_balance(uid, DAILY_AMOUNT)
        await interaction.response.send_message(f"✅ Gavai {coins(DAILY_AMOUNT)}. Dabar: {coins(nb)}", ephemeral=True)


@client.tree.command(name="roulette", description="Ruletė: red/black/green")
async def roulette(interaction: discord.Interaction, spalva: str, suma: int):
    choice = spalva.lower().strip()
    if choice not in ("red", "black", "green"):
        await interaction.response.send_message("❌ Naudok: red/black/green", ephemeral=True)
        return
    bet = parse_bet(suma)
    uid = interaction.user.id
    async with lock_for(uid):
        if get_balance(uid) < bet:
            await interaction.response.send_message("❌ Per mažai coins.", ephemeral=True)
            return
        add_balance(uid, -bet)
        r = random.random()
        result = "red" if r < 0.475 else "black" if r < 0.95 else "green"
        if result == choice:
            payout = bet * ROULETTE_PAYOUT[result]
            add_balance(uid, payout)
            await interaction.response.send_message(f"🎡 {result.upper()} ✅ +{coins(payout-bet)}")
        else:
            await interaction.response.send_message(f"🎡 {result.upper()} ❌ -{coins(bet)}")


@client.tree.command(name="slots", description="Slotai (3 simboliai)")
async def slots(interaction: discord.Interaction, suma: int):
    bet = parse_bet(suma)
    uid = interaction.user.id
    async with lock_for(uid):
        if get_balance(uid) < bet:
            await interaction.response.send_message("❌ Per mažai coins.", ephemeral=True)
            return
        add_balance(uid, -bet)
        a, b, c = random.choice(SLOTS_SYMBOLS), random.choice(SLOTS_SYMBOLS), random.choice(SLOTS_SYMBOLS)
        reels = f"{a} | {b} | {c}"
        if a == b == c:
            win = bet * SLOTS_PAYOUT["triple"]
            add_balance(uid, win)
            await interaction.response.send_message(f"🎰 {reels} ✅ TRIPLE +{coins(win-bet)}")
        elif a == b or a == c or b == c:
            win = bet * SLOTS_PAYOUT["double"]
            add_balance(uid, win)
            await interaction.response.send_message(f"🎰 {reels} ✅ DOUBLE +{coins(win-bet)}")
        else:
            await interaction.response.send_message(f"🎰 {reels} ❌ -{coins(bet)}")


@client.tree.command(name="blackjack", description="Blackjack (mygtukai Hit/Stand)")
async def blackjack(interaction: discord.Interaction, suma: int):
    uid = interaction.user.id
    bet = parse_bet(suma)
    async with lock_for(uid):
        if uid in _bj_games:
            await interaction.response.send_message("❌ Jau žaidi.", ephemeral=True)
            return
        if get_balance(uid) < bet:
            await interaction.response.send_message("❌ Per mažai coins.", ephemeral=True)
            return
        add_balance(uid, -bet)
        player = [random.randint(1, 13), random.randint(1, 13)]
        dealer = [random.randint(1, 13), random.randint(1, 13)]
        _bj_games[uid] = BJState(uid=uid, bet=bet, player=player, dealer=dealer)
        p = bj_value(player)
        await interaction.response.send_message(
            f"🃏 **Blackjack**\nTavo: {cards_str(player)} (**{p}**)\nDealerio: {card_str(dealer[0])} ?",
            view=BlackjackView(uid),
        )


@client.tree.command(name="duel_rps", description="RPS dvikova dėl coins")
async def duel_rps(interaction: discord.Interaction, vartotojas: discord.Member, suma: int):
    if vartotojas.bot or vartotojas.id == interaction.user.id:
        await interaction.response.send_message("❌ Netinkamas vartotojas.", ephemeral=True)
        return
    bet = parse_bet(suma)
    view = AcceptDuelView(interaction.user.id, vartotojas.id, bet, "rps")
    await interaction.response.send_message(f"⚔️ {vartotojas.mention}, priimi RPS dvikovą dėl {coins(bet)}?", view=view)


@client.tree.command(name="coinflip_duel", description="Coinflip dvikova dėl coins")
async def coinflip_duel(interaction: discord.Interaction, vartotojas: discord.Member, suma: int):
    if vartotojas.bot or vartotojas.id == interaction.user.id:
        await interaction.response.send_message("❌ Netinkamas vartotojas.", ephemeral=True)
        return
    bet = parse_bet(suma)
    view = AcceptDuelView(interaction.user.id, vartotojas.id, bet, "coinflip")
    await interaction.response.send_message(f"🪙 {vartotojas.mention}, priimi coinflip dvikovą dėl {coins(bet)}?", view=view)


@client.event
async def on_ready():
    log.info(f"✅ Prisijungė kaip {client.user} (ID: {client.user.id})")


@client.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return
    if message.channel.id == FEEDBACK_CHANNEL_ID:
        await client.update_feedback_counter_bottom()
    if message.channel.id == GAMES_CHANNEL_ID:
        await client.update_games_list_bottom()


if __name__ == "__main__":
    if TOKEN == "PASTE_YOUR_TOKEN_HERE" or not TOKEN.strip():
        raise RuntimeError("Įklijuok tokeną į TOKEN = \"...\" viršuje (bot.py).")
    client.run(TOKEN)
