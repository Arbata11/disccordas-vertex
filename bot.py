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
TOKEN = "MTQwNDk1MTA3Nzg4MjY5NTcxMQ.GfdMc5.Wi5FMqjsMkzZjI_b-O5zgUXYdjDwSqLoo1Pq38"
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

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("arbata-bot")


# ----------------- Helpers -----------------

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
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            balance INTEGER NOT NULL,
            last_daily INTEGER NOT NULL
        )
        """)
        con.commit()

def ensure_user(user_id: int):
    with db_connect() as con:
        cur = con.cursor()
        cur.execute("SELECT user_id FROM users WHERE user_id = ?", (user_id,))
        row = cur.fetchone()
        if not row:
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
    bal2 = bal + delta
    if bal2 < 0:
        bal2 = 0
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
        color=0x2ecc71
    )

def request_embed() -> discord.Embed:
    return discord.Embed(
        title="📝 Palik atsiliepimą",
        description=(
            "**Ar gerai tave aptarnavo?**\n\n"
            f"👇 Parašyk atsiliepimą čia:\n{FEEDBACK_CHANNEL_LINK}\n\n"
            "Pvz: kas buvo gerai / ką galim pagerinti ⭐"
        ),
        color=0x3498db
    )

def purchase_embed() -> discord.Embed:
    return discord.Embed(
        title="💳 Pirkimas (mokėjimas banku)",
        description=(
            "**Mokėjimo būdas:** tik banku\n\n"
            f"**Banko sąskaita (IBAN):** `{BANK_IBAN}`\n"
            f"**Vardas Pavardė:** {BANK_NAME}\n\n"
            "📝 **Svarbu:** į mokėjimo paskirtį įrašyk savo **Discord vardą** ir ką perki "
            "(pvz. *VIP 1 mėn*)."
        ),
        color=0xf1c40f
    )

def games_embed() -> discord.Embed:
    return discord.Embed(
        title="🎮 Žaidimai (komandos)",
        description=(
            "**🎰 Casino:** `/bal` `/daily` `/roulette` `/slots` `/blackjack`\n"
            "**🤝 Su kitais:** `/duel_rps @user suma` `/coinflip_duel @user suma` `/pay @user suma`\n"
            "**🎲 Greiti:** `/coinflip` `/dice` `/random 1 100` `/8ball klausimas`\n"
            "**🧠 Mini:** `/math` `/fasttype`\n"
            "**😂 Fun/RP:** `/rate @user` `/ship @u1 @u2` `/truth` `/dare` `/rp_situation`\n"
        ),
        color=0x9b59b6
    )

class FeedbackView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="🔗 Eiti į atsiliepimų kanalą", url=FEEDBACK_CHANNEL_LINK))


# ----------------- Locks -----------------

user_locks: Dict[int, asyncio.Lock] = {}
def lock_for(user_id: int) -> asyncio.Lock:
    if user_id not in user_locks:
        user_locks[user_id] = asyncio.Lock()
    return user_locks[user_id]

duel_locks: Dict[str, asyncio.Lock] = {}
def duel_lock(key: str) -> asyncio.Lock:
    if key not in duel_locks:
        duel_locks[key] = asyncio.Lock()
    return duel_locks[key]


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
    if c == 1: return "A"
    if c == 11: return "J"
    if c == 12: return "Q"
    if c == 13: return "K"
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

bj_games: Dict[int, BJState] = {}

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
        state = bj_games.get(self.uid)
        if not state or state.done:
            await interaction.response.send_message("Žaidimas baigtas.", ephemeral=True)
            return

        state.player.append(random.randint(1, 13))
        p = bj_value(state.player)

        if p > 21:
            state.done = True
            bj_games.pop(self.uid, None)
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**) — **BUST** ❌\n"
                    f"Dealerio: {cards_str(state.dealer)} (**{bj_value(state.dealer)}**)\n"
                    f"Pralaimėjai **{coins(state.bet)}**"
                ),
                view=None
            )
            return

        await interaction.response.edit_message(
            content=f"🃏 **Blackjack**\nTavo: {cards_str(state.player)} (**{p}**)\nDealerio: {card_str(state.dealer[0])} ?",
            view=self
        )

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.success)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        state = bj_games.get(self.uid)
        if not state or state.done:
            await interaction.response.send_message("Žaidimas baigtas.", ephemeral=True)
            return

        while bj_value(state.dealer) < 17:
            state.dealer.append(random.randint(1, 13))

        p = bj_value(state.player)
        d = bj_value(state.dealer)
        state.done = True
        bj_games.pop(self.uid, None)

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
                view=None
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
                view=None
            )
        else:
            await interaction.response.edit_message(
                content=(
                    f"🃏 **Blackjack**\n"
                    f"Tavo: {cards_str(state.player)} (**{p}**)\n"
                    f"Dealerio: {cards_str(state.dealer)} (**{d}**)\n"
                    f"❌ Pralaimėjai **{coins(state.bet)}**"
                ),
                view=None
            )

    async def on_timeout(self):
        state = bj_games.pop(self.uid, None)
        if state and not state.done:
            add_balance(self.uid, state.bet)


# ----------------- Duels -----------------

class RPSChoiceView(discord.ui.View):
    def __init__(self, challenger: int, target: int, bet: int):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.target = target
        self.bet = bet
        self.choices: Dict[int, str] = {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.challenger, self.target):
            await interaction.response.send_message("❌ Ne tau šita dvikova.", ephemeral=True)
            return False
        return True

    async def finish_if_ready(self, interaction: discord.Interaction):
        if self.challenger in self.choices and self.target in self.choices:
            a = self.choices[self.challenger]
            b = self.choices[self.target]

            def winner(c1, c2):
                if c1 == c2:
                    return 0
                beats = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
                return 1 if beats[c1] == c2 else 2

            w = winner(a, b)
            ch = interaction.guild.get_member(self.challenger)
            tg = interaction.guild.get_member(self.target)
            pot = self.bet * 2

            if w == 0:
                add_balance(self.challenger, self.bet)
                add_balance(self.target, self.bet)
                msg = f"🤝 **Lygiosios!** ({a} vs {b})\nGrąžinta po **{coins(self.bet)}** abiem."
            elif w == 1:
                add_balance(self.challenger, pot)
                msg = f"🏆 Laimėjo {ch.mention}! ({a} vs {b})\nGavo **{coins(pot)}**."
            else:
                add_balance(self.target, pot)
                msg = f"🏆 Laimėjo {tg.mention}! ({a} vs {b})\nGavo **{coins(pot)}**."

            await interaction.message.edit(content=msg, view=None)

    @discord.ui.button(label="🪨 Rock", style=discord.ButtonStyle.primary)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "rock"
        await interaction.response.send_message("✅ Pasirinkai Rock.", ephemeral=True)
        await self.finish_if_ready(interaction)

    @discord.ui.button(label="📄 Paper", style=discord.ButtonStyle.primary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "paper"
        await interaction.response.send_message("✅ Pasirinkai Paper.", ephemeral=True)
        await self.finish_if_ready(interaction)

    @discord.ui.button(label="✂️ Scissors", style=discord.ButtonStyle.primary)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.choices[interaction.user.id] = "scissors"
        await interaction.response.send_message("✅ Pasirinkai Scissors.", ephemeral=True)
        await self.finish_if_ready(interaction)

class CoinflipChoiceView(discord.ui.View):
    def __init__(self, challenger: int, target: int, bet: int):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.target = target
        self.bet = bet

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target:
            await interaction.response.send_message("❌ Tik pakviestas žmogus gali pasirinkti.", ephemeral=True)
            return False
        return True

    async def resolve(self, interaction: discord.Interaction, target_choice: str):
        flip = random.choice(["heads", "tails"])
        pot = self.bet * 2

        ch = interaction.guild.get_member(self.challenger)
        tg = interaction.guild.get_member(self.target)

        if flip == target_choice:
            add_balance(self.target, pot)
            msg = f"🪙 Iškrito: **{flip.upper()}**\n🏆 Laimėjo {tg.mention} ir gavo **{coins(pot)}**!"
        else:
            add_balance(self.challenger, pot)
            msg = f"🪙 Iškrito: **{flip.upper()}**\n🏆 Laimėjo {ch.mention} ir gavo **{coins(pot)}**!"

        await interaction.message.edit(content=msg, view=None)
        await interaction.response.send_message("✅ Pasirinkimas priimtas.", ephemeral=True)

    @discord.ui.button(label="Heads", style=discord.ButtonStyle.primary)
    async def heads(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.resolve(interaction, "heads")

    @discord.ui.button(label="Tails", style=discord.ButtonStyle.primary)
    async def tails(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self.resolve(interaction, "tails")

class AcceptDuelView(discord.ui.View):
    def __init__(self, challenger: int, target: int, bet: int, duel_type: str):
        super().__init__(timeout=60)
        self.challenger = challenger
        self.target = target
        self.bet = bet
        self.duel_type = duel_type

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target:
            await interaction.response.send_message("❌ Tik pakviestas žmogus gali priimti.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="✅ Priimti", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        pair_key = f"{min(self.challenger, self.target)}:{max(self.challenger, self.target)}"
        async with duel_lock(pair_key):
            if get_balance(self.challenger) < self.bet:
                await interaction.response.edit_message(content="❌ Kvietėjas nebeturi coins.", view=None)
                return
            if get_balance(self.target) < self.bet:
                await interaction.response.edit_message(content="❌ Tu nebeturi coins.", view=None)
                return

            add_balance(self.challenger, -self.bet)
            add_balance(self.target, -self.bet)

        if self.duel_type == "rps":
            view = RPSChoiceView(self.challenger, self.target, self.bet)
            await interaction.response.edit_message(
                content="🎮 **RPS dvikova!** Abu paspauskit savo pasirinkimą (Rock/Paper/Scissors).",
                view=view
            )
        else:
            view = CoinflipChoiceView(self.challenger, self.target, self.bet)
            await interaction.response.edit_message(
                content="🪙 **Coinflip dvikova!** Pakviestas pasirenka Heads/Tails.",
                view=view
            )

    @discord.ui.button(label="❌ Atsisakyti", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(content="❌ Dvikova atmesta.", view=None)


# ----------------- Bot class (bottom messages like atsiliepimai) -----------------

class Bot(discord.Client):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True  # reikalinga /math /fasttype ir on_message triggeriams
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

        # Bottom message IDs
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

    async def get_text_channel(self, channel_id: int) -> discord.TextChannel:
        ch = self.get_channel(channel_id)
        if ch is None:
            ch = await self.fetch_channel(channel_id)
        if not isinstance(ch, discord.TextChannel):
            raise RuntimeError(f"Channel {channel_id} nėra TextChannel.")
        return ch

    async def update_feedback_counter_bottom(self):
        if self._feedback_updating:
            return
        self._feedback_updating = True
        try:
            channel = await self.get_text_channel(FEEDBACK_CHANNEL_ID)

            # count only human messages (not bots, not the counter message)
            total = 0
            async for msg in channel.history(limit=None):
                if msg.author.bot:
                    continue
                if self.feedback_counter_message_id and msg.id == self.feedback_counter_message_id:
                    continue
                total += 1

            # delete old counter message -> post new at bottom
            if self.feedback_counter_message_id:
                try:
                    old = await channel.fetch_message(self.feedback_counter_message_id)
                    await old.delete()
                except discord.NotFound:
                    pass
                except discord.Forbidden:
                    log.error("❌ Reikia Manage Messages permission (trinti atsiliepimų skaitliuką).")
                    return

            new_msg = await channel.send(embed=counter_embed(total))
            self.feedback_counter_message_id = new_msg.id
            log.info(f"📌 Atsiliepimų skaitliukas atnaujintas: {total}")
        finally:
            self._feedback_updating = False

    async def update_games_list_bottom(self):
        if self._games_updating:
            return
        self._games_updating = True
        try:
            channel = await self.get_text_channel(GAMES_CHANNEL_ID)

            if self.games_list_message_id:
                try:
                    old = await channel.fetch_message(self.games_list_message_id)
                    await old.delete()
                except discord.NotFound:
                    pass
                except discord.Forbidden:
                    log.error("❌ Reikia Manage Messages permission (trinti žaidimų sąrašo žinutę).")
                    return

            new_msg = await channel.send(embed=games_embed())
            self.games_list_message_id = new_msg.id
            log.info("📌 Žaidimų sąrašas atnaujintas (apačioje).")
        finally:
            self._games_updating = False


bot = Bot()


# ----------------- Base / Existing commands -----------------

@bot.tree.command(name="ping", description="Testas")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message("Pong ✅", ephemeral=True)

@bot.tree.command(name="pirkti", description="Parodo mokėjimo informaciją (banku)")
async def pirkti(interaction: discord.Interaction):
    await interaction.response.send_message(embed=purchase_embed())

@bot.tree.command(name="pirko", description="Patvirtina pirkimą ir uždeda Pirkėjas rolę (adminams)")
@app_commands.describe(vartotojas="Kam uždėti Pirkėjas rolę")
async def pirko(interaction: discord.Interaction, vartotojas: discord.Member):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik savininkas arba administratoriai.", ephemeral=True)
        return

    role = interaction.guild.get_role(BUYER_ROLE_ID) if interaction.guild else None
    if role is None:
        await interaction.response.send_message(f"❌ Nerandu rolės ID: {BUYER_ROLE_ID}", ephemeral=True)
        return

    try:
        await vartotojas.add_roles(role, reason=f"Pirkimas patvirtintas: {interaction.user}")
        await interaction.response.send_message(f"✅ {vartotojas.mention} uždėta rolė **{role.name}**.", ephemeral=True)
    except discord.Forbidden:
        await interaction.response.send_message(
            "❌ Botui trūksta teisių uždėti roles.\n"
            "Patikrink: **Manage Roles** + boto rolė aukščiau už Pirkėjas rolę.",
            ephemeral=True
        )

@bot.tree.command(name="atsiliepimas", description="Įmeta atsiliepimo kvietimą (tik adminams)")
async def atsiliepimas(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik savininkas arba administratoriai.", ephemeral=True)
        return
    await interaction.channel.send(embed=request_embed(), view=FeedbackView())
    await interaction.response.send_message("✅ Žinutė įmesta į šitą kanalą.", ephemeral=True)

@bot.tree.command(name="init_skaicius", description="Sukuria/atnaujina atsiliepimų skaitliuką (apačioje)")
async def init_skaicius(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik savininkas arba administratoriai.", ephemeral=True)
        return
    await interaction.response.send_message("✅ Atnaujinu skaitliuką...", ephemeral=True)
    await bot.update_feedback_counter_bottom()

@bot.tree.command(name="init_zaidimai", description="Sukuria/atnaujina žaidimų sąrašą (apačioje) žaidimų kanale")
async def init_zaidimai(interaction: discord.Interaction):
    if not is_admin_or_owner(interaction):
        await interaction.response.send_message("❌ Tik savininkas arba administratoriai.", ephemeral=True)
        return
    await interaction.response.send_message("✅ Atnaujinu žaidimų sąrašą...", ephemeral=True)
    await bot.update_games_list_bottom()


# ----------------- Casino economy commands -----------------

@bot.tree.command(name="bal", description="Parodo tavo coin balansą")
async def bal(interaction: discord.Interaction):
    b = get_balance(interaction.user.id)
    await interaction.response.send_message(f"Tavo balansas: **{coins(b)}**", ephemeral=True)

@bot.tree.command(name="daily", description="Pasiimk kasdienį bonusą (1 kartą per 24h)")
async def daily(interaction: discord.Interaction):
    uid = interaction.user.id
    async with lock_for(uid):
        last = get_last_daily(uid)
        t = now_ts()
        if t - last < DAILY_COOLDOWN_SECONDS:
            left = DAILY_COOLDOWN_SECONDS - (t - last)
            hours = left // 3600
            minutes = (left % 3600) // 60
            await interaction.response.send_message(
                f"⏳ Daily jau paimtas. Bandyk po **{hours}h {minutes}m**.",
                ephemeral=True
            )
            return

        set_last_daily(uid, t)
        newb = add_balance(uid, DAILY_AMOUNT)
        await interaction.response.send_message(
            f"✅ Pasiėmei daily: **{coins(DAILY_AMOUNT)}**\nDabar turi: **{coins(newb)}**",
            ephemeral=True
        )

@bot.tree.command(name="pay", description="Pervesti coins kitam")
@app_commands.describe(vartotojas="Kam pervesti", suma="Kiek pervesti")
async def pay(interaction: discord.Interaction, vartotojas: discord.Member, suma: int):
    if vartotojas.bot:
        await interaction.response.send_message("❌ Botams pervesti negalima.", ephemeral=True)
        return
    if vartotojas.id == interaction.user.id:
        await interaction.response.send_message("❌ Sau pervesti negalima.", ephemeral=True)
        return

    amt = parse_bet(suma)
    uid = interaction.user.id
    vid = vartotojas.id

    first, second = (uid, vid) if uid < vid else (vid, uid)
    async with lock_for(first):
        async with lock_for(second):
            b = get_balance(uid)
            if b < amt:
                await interaction.response.send_message(f"❌ Neturi tiek coins. Turi: {coins(b)}", ephemeral=True)
                return
            add_balance(uid, -amt)
            add_balance(vid, amt)
            await interaction.response.send_message(f"✅ Pervedei {vartotojas.mention} **{coins(amt)}**.", ephemeral=True)

@bot.tree.command(name="roulette", description="Ruletė: red/black/green")
@app_commands.describe(spalva="red / black / green", suma="Statymas coins")
async def roulette(interaction: discord.Interaction, spalva: str, suma: int):
    choice = spalva.lower().strip()
    if choice not in ("red", "black", "green"):
        await interaction.response.send_message("❌ Spalva turi būti: `red`, `black` arba `green`.", ephemeral=True)
        return

    bet = parse_bet(suma)
    uid = interaction.user.id

    async with lock_for(uid):
        b = get_balance(uid)
        if b < bet:
            await interaction.response.send_message(f"❌ Neturi tiek coins. Turi: {coins(b)}", ephemeral=True)
            return

        add_balance(uid, -bet)

        r = random.random()
        if r < 0.475:
            result = "red"
        elif r < 0.95:
            result = "black"
        else:
            result = "green"

        if result == choice:
            payout = bet * ROULETTE_PAYOUT[result]
            add_balance(uid, payout)
            nb = get_balance(uid)
            await interaction.response.send_message(
                f"🎡 Iškrito: **{result.upper()}**\n✅ Laimėjai **{coins(payout - bet)}**\nBalansas: **{coins(nb)}**"
            )
        else:
            nb = get_balance(uid)
            await interaction.response.send_message(
                f"🎡 Iškrito: **{result.upper()}**\n❌ Pralaimėjai **{coins(bet)}**\nBalansas: **{coins(nb)}**"
            )

@bot.tree.command(name="slots", description="Slotai (3 simboliai)")
@app_commands.describe(suma="Statymas coins")
async def slots(interaction: discord.Interaction, suma: int):
    bet = parse_bet(suma)
    uid = interaction.user.id

    async with lock_for(uid):
        b = get_balance(uid)
        if b < bet:
            await interaction.response.send_message(f"❌ Neturi tiek coins. Turi: {coins(b)}", ephemeral=True)
            return

        add_balance(uid, -bet)
        a, c, d = (random.choice(SLOTS_SYMBOLS), random.choice(SLOTS_SYMBOLS), random.choice(SLOTS_SYMBOLS))
        reels = f"{a} | {c} | {d}"

        if a == c == d:
            win = bet * SLOTS_PAYOUT["triple"]
            add_balance(uid, win)
            nb = get_balance(uid)
            await interaction.response.send_message(
                f"🎰 {reels}\n✅ TRIPLE! Laimėjai **{coins(win - bet)}**\nBalansas: **{coins(nb)}**"
            )
        elif a == c or a == d or c == d:
            win = bet * SLOTS_PAYOUT["double"]
            add_balance(uid, win)
            nb = get_balance(uid)
            await interaction.response.send_message(
                f"🎰 {reels}\n✅ DOUBLE! Laimėjai **{coins(win - bet)}**\nBalansas: **{coins(nb)}**"
            )
        else:
            nb = get_balance(uid)
            await interaction.response.send_message(
                f"🎰 {reels}\n❌ Nepasisekė. Pralaimėjai **{coins(bet)}**\nBalansas: **{coins(nb)}**"
            )

@bot.tree.command(name="blackjack", description="Blackjack prieš dealerį")
@app_commands.describe(suma="Statymas coins")
async def blackjack(interaction: discord.Interaction, suma: int):
    uid = interaction.user.id
    bet = parse_bet(suma)

    async with lock_for(uid):
        if uid in bj_games:
            await interaction.response.send_message("❌ Jau žaidi blackjack. Užbaik pirmą.", ephemeral=True)
            return
        b = get_balance(uid)
        if b < bet:
            await interaction.response.send_message(f"❌ Neturi tiek coins. Turi: {coins(b)}", ephemeral=True)
            return

        add_balance(uid, -bet)
        player = [random.randint(1, 13), random.randint(1, 13)]
        dealer = [random.randint(1, 13), random.randint(1, 13)]
        bj_games[uid] = BJState(uid=uid, bet=bet, player=player, dealer=dealer)

        p = bj_value(player)
        view = BlackjackView(uid)

        if p == 21:
            bj_games.pop(uid, None)
            win = int(bet * 2.5)
            add_balance(uid, win)
            await interaction.response.send_message(
                f"🃏 **Blackjack**\nTavo: {cards_str(player)} (**21**) ✅\nDealerio: {card_str(dealer[0])} ?\n🎉 BLACKJACK! Laimėjai **{coins(win - bet)}**"
            )
            return

        await interaction.response.send_message(
            f"🃏 **Blackjack**\nTavo: {cards_str(player)} (**{p}**)\nDealerio: {card_str(dealer[0])} ?",
            view=view
        )


# ----------------- Duel commands -----------------

@bot.tree.command(name="duel_rps", description="Dvikova: Rock/Paper/Scissors dėl coins")
@app_commands.describe(vartotojas="Su kuo", suma="Statymas coins")
async def duel_rps(interaction: discord.Interaction, vartotojas: discord.Member, suma: int):
    if vartotojas.bot or vartotojas.id == interaction.user.id:
        await interaction.response.send_message("❌ Pasirink tikrą žmogų (ne save, ne botą).", ephemeral=True)
        return
    bet = parse_bet(suma)

    view = AcceptDuelView(challenger=interaction.user.id, target=vartotojas.id, bet=bet, duel_type="rps")
    await interaction.response.send_message(
        f"⚔️ {vartotojas.mention}, {interaction.user.mention} kviečia į **RPS dvikovą** dėl **{coins(bet)}**.",
        view=view
    )

@bot.tree.command(name="coinflip_duel", description="Dvikova: coinflip dėl coins")
@app_commands.describe(vartotojas="Su kuo", suma="Statymas coins")
async def coinflip_duel(interaction: discord.Interaction, vartotojas: discord.Member, suma: int):
    if vartotojas.bot or vartotojas.id == interaction.user.id:
        await interaction.response.send_message("❌ Pasirink tikrą žmogų (ne save, ne botą).", ephemeral=True)
        return
    bet = parse_bet(suma)

    view = AcceptDuelView(challenger=interaction.user.id, target=vartotojas.id, bet=bet, duel_type="coinflip")
    await interaction.response.send_message(
        f"🪙 {vartotojas.mention}, {interaction.user.mention} kviečia į **coinflip dvikovą** dėl **{coins(bet)}**.",
        view=view
    )


# ----------------- Fun / extra games -----------------

EIGHTBALL = [
    "Taip ✅", "Ne ❌", "Galbūt 🤔", "Labai tikėtina ✅", "Mažai šansų ❌",
    "Paklausk vėliau ⏳", "100% ✅", "Nemanau ❌"
]
TRUTHS = [
    "Koks tavo didžiausias fail'as RP?",
    "Ar esi kada gavęs baną? Už ką?",
    "Koks buvo juokingiausias momentas serveryje?",
    "Kas tavo mėgstamiausia rolė/veikla RP?"
]
DARES = [
    "Parašyk į chat: 'ARBATA FAMILY on top 🔥'",
    "Per 10 sek. parašyk 3 emoji kurie apibūdina tavo RP 🎭",
    "Pakeisk nick'ą 5 minutėm į 'Lag Master' 😅"
]
RP_SITUATIONS = [
    "Policija tave sustabdo už greitį. Ką darai?",
    "Matai avariją mieste. Kaip reaguoji RP?",
    "Tave bando apiplėšti. Koks tavo planas?",
    "Gavai darbą mechanikų. Pirmas klientas labai piktas — ką sakai?"
]

@bot.tree.command(name="coinflip", description="Mesti monetą")
async def coinflip(interaction: discord.Interaction):
    await interaction.response.send_message(f"🪙 Iškrito: **{random.choice(['HEADS', 'TAILS'])}**")

@bot.tree.command(name="dice", description="Mesti kauliuką (1-6)")
async def dice(interaction: discord.Interaction):
    await interaction.response.send_message(f"🎲 Iškrito: **{random.randint(1, 6)}**")

@bot.tree.command(name="random", description="Atsitiktinis skaičius")
@app_commands.describe(nuo="Nuo", iki="Iki")
async def random_cmd(interaction: discord.Interaction, nuo: int, iki: int):
    if nuo > iki:
        await interaction.response.send_message("❌ 'nuo' turi būti mažiau arba lygu 'iki'.", ephemeral=True)
        return
    await interaction.response.send_message(f"🎯 Tavo skaičius: **{random.randint(nuo, iki)}**")

@bot.tree.command(name="8ball", description="Magiškas atsakymas į klausimą")
@app_commands.describe(klausimas="Užduok klausimą")
async def eightball(interaction: discord.Interaction, klausimas: str):
    await interaction.response.send_message(f"🎱 **{random.choice(EIGHTBALL)}**")

@bot.tree.command(name="rate", description="Įvertina žmogų 1-10")
async def rate(interaction: discord.Interaction, vartotojas: discord.Member):
    await interaction.response.send_message(f"⭐ {vartotojas.mention} yra **{random.randint(1, 10)}/10**")

@bot.tree.command(name="ship", description="Suderinamumas %")
async def ship(interaction: discord.Interaction, u1: discord.Member, u2: discord.Member):
    await interaction.response.send_message(f"💖 {u1.mention} + {u2.mention} = **{random.randint(1, 100)}%**")

@bot.tree.command(name="truth", description="Truth klausimas")
async def truth(interaction: discord.Interaction):
    await interaction.response.send_message(f"😳 **Truth:** {random.choice(TRUTHS)}")

@bot.tree.command(name="dare", description="Dare iššūkis")
async def dare(interaction: discord.Interaction):
    await interaction.response.send_message(f"😈 **Dare:** {random.choice(DARES)}")

@bot.tree.command(name="rp_situation", description="RP situacija")
async def rp_situation(interaction: discord.Interaction):
    await interaction.response.send_message(f"🚓 **RP:** {random.choice(RP_SITUATIONS)}")

@bot.tree.command(name="math", description="Matematikos mini žaidimas (atsakyk per 15s)")
async def math_game(interaction: discord.Interaction):
    a = random.randint(2, 20)
    b = random.randint(2, 20)
    op = random.choice(["+", "-", "*"])
    if op == "+":
        ans = a + b
    elif op == "-":
        ans = a - b
    else:
        ans = a * b

    await interaction.response.send_message(f"🧠 **Math:** {a} {op} {b} = ? (rašyk atsakymą per 15s)")

    def check(m: discord.Message):
        return (
            m.author.id == interaction.user.id and
            m.channel.id == interaction.channel.id
        )

    try:
        msg = await bot.wait_for("message", check=check, timeout=15)
        try:
            user_ans = int(msg.content.strip())
        except ValueError:
            await interaction.followup.send("❌ Reikėjo parašyti skaičių.")
            return

        if user_ans == ans:
            await interaction.followup.send("✅ Teisingai! 🎉")
        else:
            await interaction.followup.send(f"❌ Neteisingai. Teisingas atsakymas: **{ans}**")
    except asyncio.TimeoutError:
        await interaction.followup.send("⏳ Laikas baigėsi!")

@bot.tree.command(name="fasttype", description="Kas greičiau parašys žodį (15s)")
async def fasttype(interaction: discord.Interaction):
    word = random.choice(["arbata", "fivem", "discord", "roleplay", "mechanic", "policija", "driftas", "bankas"])
    await interaction.response.send_message(f"⌨️ **FastType:** pirmas parašyk tiksliai: **{word}** (15s)")

    def check(m: discord.Message):
        return (
            m.channel.id == interaction.channel.id and
            not m.author.bot and
            m.content.strip().lower() == word.lower()
        )

    try:
        msg = await bot.wait_for("message", check=check, timeout=15)
        await interaction.followup.send(f"🏆 Laimėjo {msg.author.mention}!")
    except asyncio.TimeoutError:
        await interaction.followup.send("⏳ Niekas nespėjo!")


# ----------------- Events (bottom updates) -----------------

@bot.event
async def on_ready():
    log.info(f"✅ Prisijungė kaip {bot.user} (ID: {bot.user.id})")

@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    # Atsiliepimų kanalas -> atnaujinti skaitliuką apačioje
    if message.channel.id == FEEDBACK_CHANNEL_ID:
        await bot.update_feedback_counter_bottom()
        return

    # Žaidimų kanalas -> atnaujinti žaidimų sąrašą apačioje
    if message.channel.id == GAMES_CHANNEL_ID:
        await bot.update_games_list_bottom()
        return


bot.run(TOKEN)
