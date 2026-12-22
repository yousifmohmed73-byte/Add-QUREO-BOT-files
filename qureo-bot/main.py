
import os
import re
import sqlite3
import logging
from collections import defaultdict, deque
from datetime import datetime, timezone

from dotenv import load_dotenv
from telegram import (
    Update, InlineKeyboardButton, InlineKeyboardMarkup,
    ChatPermissions
)
from telegram.constants import ChatType
from telegram.ext import (
    Application, CommandHandler, MessageHandler,
    CallbackQueryHandler, ChatMemberHandler,
    ContextTypes, filters
)

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN", "").strip()
OWNER_ID = int(os.getenv("OWNER_ID", "0"))
DB_PATH = os.getenv("DATABASE_PATH", "qureo_bot.db")

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(message)s",
    level=logging.INFO
)
logger = logging.getLogger("QUREO_BOT")

db = sqlite3.connect(DB_PATH, check_same_thread=False)
db.row_factory = sqlite3.Row

flood = defaultdict(deque)

def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS settings (
        chat_id INTEGER PRIMARY KEY,
        welcome INTEGER DEFAULT 1,
        links INTEGER DEFAULT 1,
        lock INTEGER DEFAULT 0,
        rules TEXT DEFAULT 'احترم جميع الأعضاء. ممنوع السبام والإعلانات.'
    );

    CREATE TABLE IF NOT EXISTS warnings (
        chat_id INTEGER,
        user_id INTEGER,
        count INTEGER DEFAULT 0,
        PRIMARY KEY(chat_id, user_id)
    );

    CREATE TABLE IF NOT EXISTS logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chat_id INTEGER,
        actor_id INTEGER,
        target_id INTEGER,
        action TEXT,
        created_at TEXT
    );
    """)
    db.commit()


def get_settings(chat_id):
    db.execute(
        "INSERT OR IGNORE INTO settings(chat_id) VALUES(?)",
        (chat_id,)
    )
    db.commit()
    return db.execute(
        "SELECT * FROM settings WHERE chat_id=?",
        (chat_id,)
    ).fetchone()


def setting(chat_id, key, value):
    allowed = {"welcome", "links", "lock", "rules"}
    if key not in allowed:
        return
    db.execute(
        f"UPDATE settings SET {key}=? WHERE chat_id=?",
        (value, chat_id)
    )
    db.commit()


def log_action(chat_id, actor, target, action):
    db.execute(
        """INSERT INTO logs
        (chat_id, actor_id, target_id, action, created_at)
        VALUES (?, ?, ?, ?, ?)""",
        (
            chat_id, actor, target, action,
            datetime.now(timezone.utc).isoformat()
        )
    )
    db.commit()


def is_owner(user_id):
    return OWNER_ID != 0 and user_id == OWNER_ID


async def is_group_admin(update, context):
    user = update.effective_user
    chat = update.effective_chat

    if not user or not chat:
        return False

    if is_owner(user.id):
        return True

    try:
        member = await context.bot.get_chat_member(
            chat.id, user.id
        )
        return member.status in ("administrator", "creator")
    except Exception:
        return False


async def admin_required(update, context):
    if not await is_group_admin(update, context):
        if update.message:
            await update.message.reply_text(
                "⛔ هذا الأمر مخصص للمالك والمشرفين."
            )
        return False
    return True


def get_target(update):
    if update.message and update.message.reply_to_message:
        return update.message.reply_to_message.from_user
    return None


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    if update.effective_chat.type == ChatType.PRIVATE:
        await update.message.reply_text(
            f"أهلاً {user.first_name} 👋\n\n"
            "أنا QUREO BOT، بوت إدارة وحماية مجموعات كيرو.\n"
            "استخدم /help لمعرفة الأوامر."
        )
        if is_owner(user.id):
            await update.message.reply_text(
                "👑 أنت مالك البوت.",
                reply_markup=owner_keyboard()
            )


async def help_command(update, context):
    text = (
        "🤖 أوامر QUREO BOT\n\n"
        "/panel - لوحة التحكم\n"
        "/rules - قوانين الجروب\n"
        "/stats - إحصائيات الجروب\n\n"
        "أوامر المشرفين (بالرد على رسالة العضو):\n"
        "/ban - حظر\n"
        "/unban - فك الحظر بالرد على رسالة العضو\n"
        "/kick - طرد\n"
        "/mute - كتم\n"
        "/unmute - فك الكتم\n"
        "/warn - تحذير\n"
        "/lock - قفل المحادثة\n"
        "/unlock - فتح المحادثة\n"
        "/purge - حذف الرسائل السابقة"
    )
    await update.message.reply_text(text)


def owner_keyboard():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🛡 الحماية", callback_data="security"),
            InlineKeyboardButton("👥 الأعضاء", callback_data="members")
        ],
        [
            InlineKeyboardButton("📢 الترحيب", callback_data="welcome"),
            InlineKeyboardButton("🔗 منع الروابط", callback_data="links")
        ],
        [
            InlineKeyboardButton("📊 الإحصائيات", callback_data="stats"),
            InlineKeyboardButton("📜 سجل العمليات", callback_data="logs")
        ]
    ])


async def panel(update, context):
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ لوحة التحكم للمالك فقط.")
        return

    await update.message.reply_text(
        "👑 لوحة تحكم QUREO BOT\nاختر القسم:",
        reply_markup=owner_keyboard()
    )


async def panel_callback(update, context):
    query = update.callback_query
    await query.answer()

    if not is_owner(query.from_user.id):
        await query.answer("هذه اللوحة للمالك فقط.", show_alert=True)
        return

    chat_id = query.message.chat_id
    s = get_settings(chat_id)

    if query.data == "security":
        text = (
            "🛡 إعدادات الحماية\n"
            f"منع الروابط: {'مفعل' if s['links'] else 'متوقف'}\n"
            f"قفل المحادثة: {'مفعل' if s['lock'] else 'متوقف'}"
        )
    elif query.data == "members":
        text = "👥 إدارة الأعضاء\nاستخدم أوامر الحظر والكتم والتحذير بالرد على رسالة العضو."
    elif query.data == "welcome":
        setting(chat_id, "welcome", 0 if s["welcome"] else 1)
        s = get_settings(chat_id)
        text = f"📢 الترحيب الآن: {'مفعل' if s['welcome'] else 'متوقف'}"
    elif query.data == "links":
        setting(chat_id, "links", 0 if s["links"] else 1)
        s = get_settings(chat_id)
        text = f"🔗 منع الروابط الآن: {'مفعل' if s['links'] else 'متوقف'}"
    elif query.data == "stats":
        count = db.execute(
            "SELECT COUNT(*) FROM warnings WHERE chat_id=?",
            (chat_id,)
        ).fetchone()[0]
        text = f"📊 عدد سجلات التحذيرات: {count}"
    elif query.data == "logs":
        rows = db.execute(
            "SELECT action, created_at FROM logs WHERE chat_id=? ORDER BY id DESC LIMIT 5",
            (chat_id,)
        ).fetchall()
        text = "📜 آخر العمليات:\n" + (
            "\n".join(f"• {r['action']} — {r['created_at'][:16]}" for r in rows)
            if rows else "لا توجد عمليات مسجلة."
        )
    else:
        text = "القسم غير معروف."

    await query.edit_message_text(
        text,
        reply_markup=InlineKeyboardMarkup([[
            InlineKeyboardButton("⬅️ العودة", callback_data="home")
        ]])
    )

    # العودة للقائمة الرئيسية
    if query.data == "home":
        await query.edit_message_text(
            "👑 لوحة تحكم QUREO BOT",
            reply_markup=owner_keyboard()
        )


async def ban(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return
    if target.id == OWNER_ID:
        await update.message.reply_text("لا يمكن حظر مالك البوت.")
        return
    await context.bot.ban_chat_member(update.effective_chat.id, target.id)
    log_action(update.effective_chat.id, update.effective_user.id, target.id, "حظر")
    await update.message.reply_text(f"🚫 تم حظر {target.first_name}.")


async def unban(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return
    await context.bot.unban_chat_member(
        update.effective_chat.id, target.id
    )
    log_action(update.effective_chat.id, update.effective_user.id, target.id, "فك الحظر")
    await update.message.reply_text("✅ تم فك الحظر.")


async def kick(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return
    await context.bot.ban_chat_member(update.effective_chat.id, target.id)
    await context.bot.unban_chat_member(update.effective_chat.id, target.id)
    log_action(update.effective_chat.id, update.effective_user.id, target.id, "طرد")
    await update.message.reply_text("👢 تم طرد العضو.")


async def mute(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return
    await context.bot.restrict_chat_member(
        update.effective_chat.id,
        target.id,
        ChatPermissions(can_send_messages=False)
    )
    log_action(update.effective_chat.id, update.effective_user.id, target.id, "كتم")
    await update.message.reply_text("🔇 تم كتم العضو.")


async def unmute(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return
    await context.bot.restrict_chat_member(
        update.effective_chat.id,
        target.id,
        ChatPermissions(
            can_send_messages=True,
            can_send_audios=True,
            can_send_documents=True,
            can_send_photos=True,
            can_send_videos=True,
            can_send_video_notes=True,
            can_send_voice_notes=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True
        )
    )
    log_action(update.effective_chat.id, update.effective_user.id, target.id, "فك الكتم")
    await update.message.reply_text("🔊 تم فك الكتم.")


async def warn(update, context):
    if not await admin_required(update, context):
        return
    target = get_target(update)
    if not target:
        await update.message.reply_text("استخدم الأمر بالرد على رسالة العضو.")
        return

    chat_id = update.effective_chat.id
    db.execute(
        """INSERT INTO warnings(chat_id, user_id, count)
        VALUES(?, ?, 1)
        ON CONFLICT(chat_id, user_id)
        DO UPDATE SET count=count+1""",
        (chat_id, target.id)
    )
    db.commit()

    count = db.execute(
        "SELECT count FROM warnings WHERE chat_id=? AND user_id=?",
        (chat_id, target.id)
    ).fetchone()["count"]

    log_action(chat_id, update.effective_user.id, target.id, "تحذير")
    await update.message.reply_text(
        f"⚠️ تحذير لـ {target.first_name}\n"
        f"عدد التحذيرات: {count}/3"
    )

    if count >= 3:
        await context.bot.restrict_chat_member(
            chat_id, target.id,
            ChatPermissions(can_send_messages=False)
        )
        await update.message.reply_text(
            "🔇 وصل العضو إلى 3 تحذيرات وتم كتمه."
        )


async def lock_group(update, context):
    if not await admin_required(update, context):
        return
    await context.bot.set_chat_permissions(
        update.effective_chat.id,
        ChatPermissions(can_send_messages=False)
    )
    setting(update.effective_chat.id, "lock", 1)
    log_action(update.effective_chat.id, update.effective_user.id, 0, "قفل الجروب")
    await update.message.reply_text("🔒 تم قفل المحادثة.")


async def unlock_group(update, context):
    if not await admin_required(update, context):
        return
    await context.bot.set_chat_permissions(
        update.effective_chat.id,
        ChatPermissions(
            can_send_messages=True,
            can_send_audios=True,
            can_send_documents=True,
            can_send_photos=True,
            can_send_videos=True,
            can_send_video_notes=True,
            can_send_voice_notes=True,
            can_send_polls=True,
            can_send_other_messages=True,
            can_add_web_page_previews=True
        )
    )
    setting(update.effective_chat.id, "lock", 0)
    log_action(update.effective_chat.id, update.effective_user.id, 0, "فتح الجروب")
    await update.message.reply_text("🔓 تم فتح المحادثة.")


async def rules(update, context):
    s = get_settings(update.effective_chat.id)
    await update.message.reply_text("📜 قوانين الجروب:\n" + s["rules"])


async def stats(update, context):
    chat = update.effective_chat
    try:
        members = await context.bot.get_chat_member_count(chat.id)
    except Exception:
        members = "غير متاح"

    warnings = db.execute(
        "SELECT COUNT(*) FROM warnings WHERE chat_id=?",
        (chat.id,)
    ).fetchone()[0]

    await update.message.reply_text(
        f"📊 إحصائيات الجروب\n"
        f"👥 عدد الأعضاء: {members}\n"
        f"⚠️ سجلات التحذيرات: {warnings}"
    )


async def purge(update, context):
    if not await admin_required(update, context):
        return
    if not update.message.reply_to_message:
        await update.message.reply_text("استخدم /purge بالرد على أول رسالة تريد حذفها.")
        return

    start_id = update.message.reply_to_message.message_id
    end_id = update.message.message_id
    deleted = 0

    for message_id in range(start_id, end_id + 1):
        try:
            await context.bot.delete_message(
                update.effective_chat.id, message_id
            )
            deleted += 1
        except Exception:
            pass

    log_action(update.effective_chat.id, update.effective_user.id, 0, "حذف رسائل")
    await context.bot.send_message(
        update.effective_chat.id,
        f"🧹 تم حذف {deleted} رسالة."
    )


async def welcome_new_members(update, context):
    chat_id = update.effective_chat.id
    s = get_settings(chat_id)

    if not s["welcome"]:
        return

    for member in update.message.new_chat_members:
        if member.is_bot:
            continue
        await update.message.reply_text(
            f"أهلاً وسهلاً {member.mention_html()} 👋\n"
            "نورت جروب كيرو ❤️\n"
            "يرجى الالتزام بقوانين المجموعة.",
            parse_mode="HTML"
        )


async def moderate_message(update, context):
    message = update.effective_message
    if not message or not update.effective_chat:
        return
    if update.effective_chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return
    if not message.from_user or message.from_user.is_bot:
        return

    chat_id = update.effective_chat.id
    user_id = message.from_user.id
    s = get_settings(chat_id)

    # لا نطبق الحماية على مالك البوت أو مشرفي الجروب
    try:
        member = await context.bot.get_chat_member(chat_id, user_id)
        if member.status in ("administrator", "creator") or is_owner(user_id):
            return
    except Exception:
        pass

    content = message.text or message.caption or ""

    # منع الروابط
    link_pattern = r"(https?://|www\.|t\.me/|telegram\.me/)"
    if s["links"] and re.search(link_pattern, content, re.IGNORECASE):
        try:
            await message.delete()
            await context.bot.send_message(
                chat_id,
                f"🚫 {message.from_user.first_name} الروابط غير مسموحة."
            )
            log_action(chat_id, 0, user_id, "حذف رابط")
        except Exception:
            logger.exception("Failed to remove link")
        return

    # مكافحة الإغراق: أكثر من 5 رسائل خلال 8 ثوانٍ
    now = datetime.now(timezone.utc).timestamp()
    queue = flood[(chat_id, user_id)]
    queue.append(now)

    while queue and now - queue[0] > 8:
        queue.popleft()

    if len(queue) > 5:
        try:
            await context.bot.restrict_chat_member(
                chat_id,
                user_id,
                ChatPermissions(can_send_messages=False)
            )
            await message.delete()
            await context.bot.send_message(
                chat_id,
                f"⚠️ تم كتم {message.from_user.first_name} بسبب الإغراق بالرسائل."
            )
            log_action(chat_id, 0, user_id, "كتم بسبب السبام")
        except Exception:
            logger.exception("Failed to restrict spammer")


async def error_handler(update, context):
    logger.error("حدث خطأ أثناء معالجة تحديث", exc_info=context.error)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN غير موجود في ملف البيئة.")
    if OWNER_ID == 0:
        raise RuntimeError("OWNER_ID غير مضبوط في ملف البيئة.")

    init_db()

    app = Application.builder().token(TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("panel", panel))
    app.add_handler(CallbackQueryHandler(panel_callback))

    app.add_handler(CommandHandler("ban", ban))
    app.add_handler(CommandHandler("unban", unban))
    app.add_handler(CommandHandler("kick", kick))
    app.add_handler(CommandHandler("mute", mute))
    app.add_handler(CommandHandler("unmute", unmute))
    app.add_handler(CommandHandler("warn", warn))
    app.add_handler(CommandHandler("lock", lock_group))
    app.add_handler(CommandHandler("unlock", unlock_group))
    app.add_handler(CommandHandler("rules", rules))
    app.add_handler(CommandHandler("stats", stats))
    app.add_handler(CommandHandler("purge", purge))

    app.add_handler(
        MessageHandler(filters.StatusUpdate.NEW_CHAT_MEMBERS, welcome_new_members)
    )
    app.add_handler(
        MessageHandler(
            (filters.TEXT | filters.CAPTION) & ~filters.COMMAND,
            moderate_message
        )
    )

    app.add_error_handler(error_handler)

    logger.info("QUREO BOT is starting...")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
