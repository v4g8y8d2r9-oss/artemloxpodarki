import asyncio
import logging
from datetime import datetime
from typing import Optional

import aiosqlite
import aiohttp
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder
from dotenv import load_dotenv
import os

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
GIFTSNIPER_API_KEY = os.getenv("GIFTSNIPER_API_KEY")

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# ====================== БАЗА ДАННЫХ ======================

async def init_db():
    async with aiosqlite.connect("gifts_bot.db") as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS watches (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                collection TEXT NOT NULL,
                model TEXT,
                backdrop TEXT,
                max_price REAL,
                min_profit_percent REAL DEFAULT 0,
                is_active INTEGER DEFAULT 1,
                created_at TEXT
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                full_name TEXT,
                is_active INTEGER DEFAULT 1,
                created_at TEXT
            )
        """)
        await db.commit()

async def add_user(user_id: int, username: str = None, full_name: str = None):
    async with aiosqlite.connect("gifts_bot.db") as db:
        await db.execute("""
            INSERT OR IGNORE INTO users (user_id, username, full_name, created_at)
            VALUES (?, ?, ?, ?)
        """, (user_id, username, full_name, datetime.now().isoformat()))
        await db.commit()

async def add_watch(user_id: int, collection: str, model: str, backdrop: str, 
                    max_price: Optional[float], min_profit: float = 0):
    async with aiosqlite.connect("gifts_bot.db") as db:
        await db.execute("""
            INSERT INTO watches (user_id, collection, model, backdrop, max_price, min_profit_percent, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (user_id, collection, model, backdrop, max_price, min_profit, datetime.now().isoformat()))
        await db.commit()

async def get_user_watches(user_id: int):
    async with aiosqlite.connect("gifts_bot.db") as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM watches WHERE user_id = ? AND is_active = 1 ORDER BY id DESC",
            (user_id,)
        )
        return await cursor.fetchall()

async def delete_watch(watch_id: int, user_id: int):
    async with aiosqlite.connect("gifts_bot.db") as db:
        await db.execute(
            "UPDATE watches SET is_active = 0 WHERE id = ? AND user_id = ?",
            (watch_id, user_id)
        )
        await db.commit()

async def get_all_active_watches():
    async with aiosqlite.connect("gifts_bot.db") as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM watches WHERE is_active = 1")
        return await cursor.fetchall()

# ====================== КЛАВИАТУРЫ ======================

def main_menu_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="📋 Мои отслеживания", callback_data="my_watches"))
    builder.row(InlineKeyboardButton(text="➕ Добавить подарок", callback_data="add_watch"))
    builder.row(InlineKeyboardButton(text="🔄 Проверить сейчас", callback_data="check_now"))
    builder.row(InlineKeyboardButton(text="ℹ️ Как это работает", callback_data="help"))
    return builder.as_markup()

def back_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(text="◀️ Назад в меню", callback_data="main_menu"))
    return builder.as_markup()

# ====================== FSM ======================

class AddWatch(StatesGroup):
    collection = State()
    model = State()
    backdrop = State()
    max_price = State()
    min_profit = State()

# ====================== ХЕНДЛЕРЫ ======================

@dp.message(CommandStart())
async def cmd_start(message: Message):
    await add_user(message.from_user.id, message.from_user.username, message.from_user.full_name)
    await message.answer(
        "👋 Привет! Я бот для поиска выгодных офферов на подарки Telegram.\n\n"
        "Добавляй интересующие подарки — я буду присылать уведомления, "
        "когда появится хороший лот.",
        reply_markup=main_menu_kb()
    )

@dp.callback_query(F.data == "main_menu")
async def cb_main_menu(callback: CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("🏠 Главное меню", reply_markup=main_menu_kb())
    await callback.answer()

@dp.callback_query(F.data == "help")
async def cb_help(callback: CallbackQuery):
    text = (
        "ℹ️ <b>Как работает бот</b>\n\n"
        "1. Добавляешь подарок (коллекция, модель, фон).\n"
        "2. Указываешь максимальную цену и/или минимальный % выгоды.\n"
        "3. Бот следит за маркетом через GiftSniper API и пишет, когда появляется подходящий лот."
    )
    await callback.message.edit_text(text, reply_markup=back_kb(), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data == "my_watches")
async def cb_my_watches(callback: CallbackQuery):
    watches = await get_user_watches(callback.from_user.id)

    if not watches:
        await callback.message.edit_text(
            "У тебя пока нет активных отслеживаний.\n\nНажми «Добавить подарок».",
            reply_markup=back_kb()
        )
        await callback.answer()
        return

    text = "📋 <b>Твои отслеживания:</b>\n\n"
    builder = InlineKeyboardBuilder()

    for w in watches:
        model = w["model"] or "любая"
        backdrop = w["backdrop"] or "любой"
        price_text = f"{w['max_price']} TON" if w["max_price"] else "без лимита"
        profit_text = f"{w['min_profit_percent']}%" if w["min_profit_percent"] else "0%"

        text += (
            f"<b>#{w['id']}</b> {w['collection']}\n"
            f"├ Модель: {model}\n"
            f"├ Фон: {backdrop}\n"
            f"├ Макс. цена: {price_text}\n"
            f"└ Мин. выгода: {profit_text}\n\n"
        )
        builder.row(
            InlineKeyboardButton(text=f"❌ Удалить #{w['id']}", callback_data=f"del_{w['id']}")
        )

    builder.row(InlineKeyboardButton(text="◀️ Назад в меню", callback_data="main_menu"))
    await callback.message.edit_text(text, reply_markup=builder.as_markup(), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data.startswith("del_"))
async def cb_delete(callback: CallbackQuery):
    watch_id = int(callback.data.split("_")[1])
    await delete_watch(watch_id, callback.from_user.id)
    await callback.answer("Удалено ✅", show_alert=True)
    await cb_my_watches(callback)

@dp.callback_query(F.data == "add_watch")
async def cb_add_watch(callback: CallbackQuery, state: FSMContext):
    await state.set_state(AddWatch.collection)
    await callback.message.edit_text(
        "Введи <b>название коллекции</b>\n(например: <code>pepe</code> или <code>durovscap</code>):",
        reply_markup=back_kb(),
        parse_mode="HTML"
    )
    await callback.answer()

@dp.message(AddWatch.collection)
async def process_collection(message: Message, state: FSMContext):
    await state.update_data(collection=message.text.strip().lower())
    await state.set_state(AddWatch.model)
    await message.answer("Введи <b>модель</b> (или напиши <code>-</code> если любая):", parse_mode="HTML")

@dp.message(AddWatch.model)
async def process_model(message: Message, state: FSMContext):
    model = None if message.text.strip() == "-" else message.text.strip()
    await state.update_data(model=model)
    await state.set_state(AddWatch.backdrop)
    await message.answer("Введи <b>фон / backdrop</b> (или <code>-</code> если любой):", parse_mode="HTML")

@dp.message(AddWatch.backdrop)
async def process_backdrop(message: Message, state: FSMContext):
    backdrop = None if message.text.strip() == "-" else message.text.strip()
    await state.update_data(backdrop=backdrop)
    await state.set_state(AddWatch.max_price)
    await message.answer(
        "Введи <b>максимальную цену в TON</b>\n"
        "(например: <code>2.8</code>)\n\n"
        "Или напиши <code>-</code>, если лимит не нужен:",
        parse_mode="HTML"
    )

@dp.message(AddWatch.max_price)
async def process_max_price(message: Message, state: FSMContext):
    text = message.text.strip().replace(",", ".")
    max_price = None
    if text != "-":
        try:
            max_price = float(text)
            if max_price <= 0:
                raise ValueError
        except ValueError:
            await message.answer("Некорректная цена. Введи число или <code>-</code>:", parse_mode="HTML")
            return

    await state.update_data(max_price=max_price)
    await state.set_state(AddWatch.min_profit)
    await message.answer(
        "Введи <b>минимальный % выгоды</b>\n"
        "(например: <code>15</code> = хочешь минимум +15%)\n\n"
        "Или напиши <code>0</code>:",
        parse_mode="HTML"
    )

@dp.message(AddWatch.min_profit)
async def process_min_profit(message: Message, state: FSMContext):
    try:
        min_profit = float(message.text.strip().replace(",", "."))
        if min_profit < 0:
            raise ValueError
    except ValueError:
        await message.answer("Введи число (0 или больше):")
        return

    data = await state.get_data()
    await add_watch(
        user_id=message.from_user.id,
        collection=data["collection"],
        model=data.get("model"),
        backdrop=data.get("backdrop"),
        max_price=data.get("max_price"),
        min_profit=min_profit
    )
    await state.clear()

    price_text = f"{data.get('max_price')} TON" if data.get("max_price") else "без лимита"
    await message.answer(
        f"✅ <b>Добавлено!</b>\n\n"
        f"<b>{data['collection']}</b>\n"
        f"Модель: {data.get('model') or 'любая'}\n"
        f"Фон: {data.get('backdrop') or 'любой'}\n"
        f"Макс. цена: {price_text}\n"
        f"Мин. выгода: {min_profit}%",
        reply_markup=main_menu_kb(),
        parse_mode="HTML"
    )

@dp.callback_query(F.data == "check_now")
async def cb_check_now(callback: CallbackQuery):
    await callback.answer("Проверяю маркет через GiftSniper...", show_alert=False)
    await check_market(force_user_id=callback.from_user.id)
    await callback.message.answer("Проверка завершена. Если были подходящие лоты — я уже прислал уведомления.")

# ====================== ПРОВЕРКА МАРКЕТА (GiftSniper) ======================

async def fetch_lots(session: aiohttp.ClientSession, collection: str):
    """Получаем лоты коллекции с GiftSniper"""
    url = f"https://giftsniper.com/api/v1/lots"
    params = {"coll": collection}
    headers = {"x-api-key": GIFTSNIPER_API_KEY}

    try:
        async with session.get(url, params=params, headers=headers, timeout=15) as resp:
            if resp.status != 200:
                logger.error(f"GiftSniper error {resp.status} for {collection}")
                return []
            data = await resp.json()
            return data.get("lots", []) if data.get("ok") else []
    except Exception as e:
        logger.error(f"Ошибка запроса к GiftSniper: {e}")
        return []

async def check_market(force_user_id: int = None):
    watches = await get_all_active_watches()
    if force_user_id:
        watches = [w for w in watches if w["user_id"] == force_user_id]

    if not watches:
        return

    # Группируем по коллекциям, чтобы не делать лишние запросы
    collections = set(w["collection"].lower() for w in watches)

    async with aiohttp.ClientSession() as session:
        for coll in collections:
            lots = await fetch_lots(session, coll)

            for lot in lots:
                price = lot.get("price")
                if price is None:
                    continue

                model = lot.get("model")
                backdrop = lot.get("backdrop")
                market = lot.get("market", "")
                link = lot.get("url") or lot.get("link") or ""

                for watch in watches:
                    if watch["collection"].lower() != coll:
                        continue
                    if watch["model"] and watch["model"].lower() != (model or "").lower():
                        continue
                    if watch["backdrop"] and watch["backdrop"].lower() != (backdrop or "").lower():
                        continue
                    if watch["max_price"] and price > watch["max_price"]:
                        continue

                    # Уведомление
                    text = (
                        f"🔥 <b>Выгодный оффер!</b>\n\n"
                        f"<b>{coll}</b>\n"
                        f"Модель: {model or '—'}\n"
                        f"Фон: {backdrop or '—'}\n"
                        f"Цена: <b>{price} TON</b>\n"
                        f"Маркет: {market}\n"
                    )
                    if link:
                        text += f"\n<a href='{link}'>Открыть лот</a>"

                    try:
                        await bot.send_message(watch["user_id"], text, parse_mode="HTML")
                    except Exception as e:
                        logger.error(f"Ошибка отправки: {e}")

async def market_loop():
    while True:
        try:
            await check_market()
        except Exception as e:
            logger.error(f"Ошибка market_loop: {e}")
        await asyncio.sleep(90)  # раз в 1.5 минуты (чтобы экономить лимиты API)

# ====================== ЗАПУСК ======================

async def main():
    await init_db()
    asyncio.create_task(market_loop())
    logger.info("Бот запущен с GiftSniper API")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
