import os
import re
import zipfile
from io import BytesIO
from datetime import datetime
from PIL import Image, ImageEnhance
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationBuilder, MessageHandler, filters, CommandHandler, ContextTypes, ConversationHandler, CallbackQueryHandler
from docx import Document
from fpdf import FPDF
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_KEN")
if not TOKEN:
    raise ValueError("BOT_KEN tidak ada di .env!")

TMP = "/data/data/com.termux/files/usr/tmp"
os.makedirs(TMP, exist_ok=True)

user_photos = {}
user_ttd = {}
user_surat_sesi = {}
user_artikel_sesi = {}

def get_font(name):
    BASE = os.path.dirname(__file__)
    custom = os.path.join(BASE, "fonts", name)
    if os.path.exists(custom):
        return custom
    possible = [
        f"/data/data/com.termux/files/usr/share/fonts/TTF/{name}",
        f"/system/fonts/{name}",
    ]
    for fp in possible:
        if os.path.exists(fp):
            return fp
    return None

BASE = os.path.dirname(__file__)
os.makedirs(os.path.join(BASE, "fonts"), exist_ok=True)

FONT_TNR = get_font("times.ttf") or get_font("DejaVuSerif.ttf") or get_font("DejaVuSans.ttf")
FONT_TNR_BOLD = get_font("timesbd.ttf") or get_font("DejaVuSerif-Bold.ttf") or FONT_TNR
FONT_ARAB = get_font("Amiri-Regular.ttf") or get_font("NotoNaskhArabic-Regular.ttf") or get_font("DejaVuSans.ttf")
FONT_ARAB_BOLD = get_font("Amiri-Bold.ttf") or FONT_ARAB

print(f"FONT TNR: {FONT_TNR}")
print(f"FONT ARAB: {FONT_ARAB}")

FONT_PATH = FONT_TNR
FONT_BOLD_PATH = FONT_TNR_BOLD

KERTAS, KOP, ALAMAT_KOP, JUDUL, TANGGAL, SALAM_BUKA, ISI, NAMA_TTD, KONFIRMASI = range(9)
ART_JUDUL, ART_PENULIS, ART_ISI, ART_KONF = range(9, 13)

def is_arabic(text):
    return bool(re.search(r'[\u0600-\u06FF]', text))

def repair_docx_if_needed(inp_path):
    try:
        with zipfile.ZipFile(inp_path, 'r') as z:
            z.testzip()
        return inp_path
    except:
        fixed_path = inp_path + ".fixed.docx"
        with zipfile.ZipFile(inp_path, 'r') as zin:
            with zipfile.ZipFile(fixed_path, 'w') as zout:
                for item in zin.namelist():
                    try:
                        data = zin.read(item)
                        zout.writestr(item, data)
                    except:
                        if item.startswith("word/media/"):
                            img = Image.new('RGB', (100, 100), color='white')
                            buffer = BytesIO()
                            img.save(buffer, format='JPEG')
                            zout.writestr(item, buffer.getvalue())
        return fixed_path

def photo_to_pdf(photo_paths, out_pdf, mode="warna"):
    images = []
    for p in photo_paths:
        img = Image.open(p)
        if mode == "bw":
            gray = img.convert("L")
            gray = ImageEnhance.Contrast(gray).enhance(2.0)
            img = gray.convert("RGB")
        else:
            img = img.convert("RGB")
        images.append(img)
    if len(images) == 1:
        images[0].save(out_pdf)
    else:
        images[0].save(out_pdf, save_all=True, append_images=images[1:])

def docx_to_pdf_func(inp, out):
    safe_inp = repair_docx_if_needed(inp)
    doc = Document(safe_inp)
    pdf = FPDF()
    pdf.add_page()
    pdf.add_font("DejaVu", "", FONT_PATH, uni=True)
    pdf.set_font("DejaVu", size=11)
    for para in doc.paragraphs:
        if para.text.strip():
            pdf.multi_cell(0, 7, para.text)
    pdf.output(out)
    if safe_inp != inp and os.path.exists(safe_inp):
        os.remove(safe_inp)

def compress_pdf_image(input_path, output_path, target_kb=950):
    img = Image.open(input_path)
    quality = 85
    while quality > 10:
        buffer = BytesIO()
        img.convert("RGB").save(buffer, format="JPEG", quality=quality, optimize=True)
        if len(buffer.getvalue()) / 1024 <= target_kb:
            break
        quality -= 5
    img.convert("RGB").save(output_path, quality=quality, optimize=True)

def get_paper_size(nama):
    sizes = {"a4": (210, 297), "f4": (215, 330), "folio": (215, 330), "letter": (215.9, 279.4), "a5": (148, 210), "legal": (215.9, 355.6)}
    return sizes.get(nama.lower(), sizes["a4"])

def buat_pdf_surat(data, logo_path, out_pdf):
    w, h = get_paper_size(data.get("kertas", "A4"))
    pdf = FPDF(orientation='P', unit='mm', format=(w, h))
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.set_margins(25, 15, 25)
    if FONT_TNR: pdf.add_font("TNR", "", FONT_TNR, uni=True)
    if FONT_TNR_BOLD: pdf.add_font("TNR", "B", FONT_TNR_BOLD, uni=True)
    if FONT_ARAB: pdf.add_font("ARAB", "", FONT_ARAB, uni=True)
    if FONT_ARAB_BOLD: pdf.add_font("ARAB", "B", FONT_ARAB_BOLD, uni=True)
    def set_font(style="", size=12, arab=False):
        try:
            pdf.set_font("ARAB" if arab else "TNR", style, size)
        except:
            pdf.set_font("Arial", style, size)
    if logo_path and os.path.exists(logo_path):
        pdf.image(logo_path, x=20, y=12, w=22)
    if data.get("kop"):
        set_font("B", 12)
        pdf.set_xy(25, 12)
        pdf.multi_cell(w-50, 6, data["kop"], align="C")
    if data.get("alamat_kop"):
        set_font("", 9)
        pdf.set_x(25)
        pdf.cell(w-50, 5, data["alamat_kop"], ln=True, align="C")
        pdf.line(25, 28, w-25, 28)
        pdf.ln(6)
    if data.get("judul"):
        set_font("B", 11, arab=is_arabic(data["judul"]))
        pdf.multi_cell(0, 7, data["judul"].upper(), align="C")
        pdf.ln(3)
    if data.get("tanggal"):
        set_font("", 11, arab=is_arabic(data["tanggal"]))
        pdf.cell(0, 7, data["tanggal"], ln=True, align="R")
        pdf.ln(3)
    if data.get("salam_buka") and data["salam_buka"].strip() != "+":
        set_font("", 11, arab=is_arabic(data["salam_buka"]))
        pdf.multi_cell(0, 7, data["salam_buka"])
        pdf.ln(2)
    if data.get("isi"):
        txt = "\n".join([l for l in data["isi"].split("\n") if l.strip() and l.strip() != "+"])
        set_font("", 11, arab=is_arabic(txt))
        pdf.multi_cell(0, 7, txt, align="J")
        pdf.ln(4)
    if data.get("salam_tutup"):
        set_font("", 11)
        pdf.cell(0, 7, "Hormat saya,", ln=True, align="L")
        pdf.ln(2)
    if data.get("nama_ttd"):
        pdf.ln(12)
        set_font("B", 11, arab=is_arabic(data["nama_ttd"]))
        pdf.cell(0, 7, data["nama_ttd"], ln=True, align="R")
    pdf.output(out_pdf)

def buat_pdf_artikel(data, out_pdf):
    w, h = get_paper_size("A4")
    pdf = FPDF(orientation='P', unit='mm', format=(w, h))
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.set_margins(25, 20, 25)
    if FONT_TNR: pdf.add_font("TNR", "", FONT_TNR, uni=True)
    if FONT_TNR_BOLD: pdf.add_font("TNR", "B", FONT_TNR_BOLD, uni=True)
    if FONT_ARAB: pdf.add_font("ARAB", "", FONT_ARAB, uni=True)
    if FONT_ARAB_BOLD: pdf.add_font("ARAB", "B", FONT_ARAB_BOLD, uni=True)
    def set_font(style="", size=12, arab=False):
        try:
            pdf.set_font("ARAB" if arab else "TNR", style, size)
        except:
            pdf.set_font("Arial", style, size)
    if data.get("judul"):
        set_font("B", 14, arab=is_arabic(data["judul"]))
        pdf.multi_cell(0, 8, data["judul"].upper(), align="C")
        pdf.ln(4)
    if data.get("penulis"):
        set_font("", 11, arab=is_arabic(data["penulis"]))
        pdf.cell(0, 6, data["penulis"], ln=True, align="C")
        pdf.ln(8)
    if data.get("isi"):
        for para in data["isi"].split("\n\n"):
            p = para.strip()
            if not p or p == "+": continue
            set_font("", 12, arab=is_arabic(p))
            pdf.multi_cell(0, 7, p, align="J")
            pdf.ln(3)
    pdf.output(out_pdf)

async def start(u, c):
    await u.message.reply_text("🤖 BOT SURAT + ARTIKEL + ARAB\n\n📸 Foto -> /scanpdf\n📄 .docx -> PDF\n📝 /surat - surat\n📰 /artikel - artikel (Judul Tebal, Penulis Miring)\nSupport Arab ✅")

async def handle_photo(u, c):
    uid = u.effective_user.id
    f = await u.message.photo[-1].get_file()
    path = os.path.join(TMP, f"{uid}_{f.file_unique_id}.jpg")
    await f.download_to_drive(path)
    if uid not in user_photos: user_photos[uid] = []
    user_photos[uid].append(path)
    await u.message.reply_text(f"Foto {len(user_photos[uid])} ✅ /scanpdf")

async def scanpdf(u, c):
    uid = u.effective_user.id
    mode = "warna"
    if c.args and c.args[0].lower() in ["bw"]: mode = "bw"
    photos = user_photos.get(uid, [])
    if not photos:
        await u.message.reply_text("Belum ada foto")
        return
    out = os.path.join(TMP, f"SCAN_{uid}.pdf")
    photo_to_pdf(photos, out, mode=mode)
    await u.message.reply_document(document=open(out, 'rb'))
    for p in photos: os.remove(p)
    user_photos[uid] = []
    os.remove(out)

async def clear_photos(u, c):
    uid = u.effective_user.id
    user_photos[uid] = []
    await u.message.reply_text("Bersih ✅")

async def kompres_handler(u, c):
    await u.message.reply_text("Kirim foto dulu")

async def handle_doc(u, c):
    doc = u.message.document
    f = await doc.get_file()
    inp = os.path.join(TMP, doc.file_name)
    await f.download_to_drive(inp)
    out = os.path.join(TMP, os.path.splitext(doc.file_name)[0] + ".pdf")
    docx_to_pdf_func(inp, out)
    await u.message.reply_document(document=open(out, 'rb'))
    os.remove(inp); os.remove(out)

async def surat_start_tombol(u, c):
    uid = u.effective_user.id
    user_surat_sesi[uid] = {"kertas": "A4", "salam_tutup": "Hormat saya,"}
    kb = [[InlineKeyboardButton("📄 A4", callback_data="kertas_A4"), InlineKeyboardButton("📄 F4", callback_data="kertas_F4")]]
    await u.message.reply_text("Step 1: Pilih kertas", reply_markup=InlineKeyboardMarkup(kb))
    return KERTAS

async def kertas_callback(u, c):
    q = u.callback_query; await q.answer()
    uid = q.from_user.id
    user_surat_sesi[uid]["kertas"] = q.data.replace("kertas_", "")
    await q.edit_message_text("Kirim KOP (/skip jika tidak)")
    return KOP

async def kop_handler(u, c):
    uid = u.effective_user.id
    if u.message.text != "/skip": user_surat_sesi[uid]["kop"] = u.message.text
    await u.message.reply_text("Kirim ALAMAT KOP (/skip)")
    return ALAMAT_KOP

async def alamat_kop_handler(u, c):
    uid = u.effective_user.id
    if u.message.text != "/skip": user_surat_sesi[uid]["alamat_kop"] = u.message.text
    await u.message.reply_text("Kirim JUDUL")
    return JUDUL

async def judul_handler(u, c):
    user_surat_sesi[u.effective_user.id]["judul"] = u.message.text
    await u.message.reply_text("Kirim TANGGAL (/today)")
    return TANGGAL

async def tanggal_handler(u, c):
    uid = u.effective_user.id
    user_surat_sesi[uid]["tanggal"] = datetime.now().strftime("Jeddah, %d %B %Y") if u.message.text == "/today" else u.message.text
    await u.message.reply_text("Kirim SALAM PEMBUKA")
    return SALAM_BUKA

async def salam_buka_handler(u, c):
    user_surat_sesi[u.effective_user.id]["salam_buka"] = u.message.text
    await u.message.reply_text("Kirim ISI SURAT")
    return ISI

async def isi_handler(u, c):
    user_surat_sesi[u.effective_user.id]["isi"] = u.message.text
    await u.message.reply_text("Kirim NAMA TTD")
    return NAMA_TTD

async def nama_ttd_handler(u, c):
    uid = u.effective_user.id
    user_surat_sesi[uid]["nama_ttd"] = u.message.text
    kb = [[InlineKeyboardButton("✅ BUAT", callback_data="buat_surat")]]
    await u.message.reply_text("Preview OK, klik buat", reply_markup=InlineKeyboardMarkup(kb))
    return KONFIRMASI

async def konfirmasi_callback(u, c):
    q = u.callback_query; await q.answer()
    uid = q.from_user.id
    out = os.path.join(TMP, f"SURAT_{uid}.pdf")
    buat_pdf_surat(user_surat_sesi[uid], None, out)
    await q.message.reply_document(document=open(out, 'rb'))
    os.remove(out); user_surat_sesi.pop(uid, None)
    return ConversationHandler.END

async def cancel_surat(u, c):
    user_surat_sesi.pop(u.effective_user.id, None)
    await u.message.reply_text("Batal")
    return ConversationHandler.END

async def artikel_start(u, c):
    uid = u.effective_user.id
    user_artikel_sesi[uid] = {}
    await u.message.reply_text("📰 ARTIKEL\nStep 1/3: Kirim JUDUL (akan jadi tebal tengah)")
    return ART_JUDUL

async def art_judul_handler(u, c):
    user_artikel_sesi[u.effective_user.id]["judul"] = u.message.text
    await u.message.reply_text("Step 2/3: Kirim PENULIS (akan jadi miring tengah)\nContoh: Oleh Muhlisin - Jeddah, 2026\n/skip jika tidak pakai")
    return ART_PENULIS

async def art_penulis_handler(u, c):
    uid = u.effective_user.id
    if u.message.text != "/skip": user_artikel_sesi[uid]["penulis"] = u.message.text
    else: user_artikel_sesi[uid]["penulis"] = ""
    await u.message.reply_text("Step 3/3: Kirim ISI ARTIKEL (boleh panjang, pisah paragraf dengan enter 2x)")
    return ART_ISI

async def art_isi_handler(u, c):
    uid = u.effective_user.id
    user_artikel_sesi[uid]["isi"] = u.message.text
    kb = [[InlineKeyboardButton("✅ BUAT PDF ARTIKEL", callback_data="buat_artikel")],[InlineKeyboardButton("❌ BATAL", callback_data="batal_artikel")]]
    await u.message.reply_text(f"Preview: {user_artikel_sesi[uid]['judul']}\nKlik buat PDF", reply_markup=InlineKeyboardMarkup(kb))
    return ART_KONF

async def art_konf_callback(u, c):
    q = u.callback_query; await q.answer()
    uid = q.from_user.id
    if q.data == "batal_artikel":
        user_artikel_sesi.pop(uid, None)
        await q.edit_message_text("Batal")
        return ConversationHandler.END
    out = os.path.join(TMP, f"ARTIKEL_{uid}.pdf")
    buat_pdf_artikel(user_artikel_sesi[uid], out)
    await q.message.reply_document(document=open(out, 'rb'), caption="Artikel jadi ✅")
    os.remove(out); user_artikel_sesi.pop(uid, None)
    return ConversationHandler.END

async def cancel_artikel(u, c):
    user_artikel_sesi.pop(u.effective_user.id, None)
    await u.message.reply_text("Batal")
    return ConversationHandler.END

surat_conv_handler = ConversationHandler(
    entry_points=[CommandHandler("surat", surat_start_tombol)],
    states={
        KERTAS: [CallbackQueryHandler(kertas_callback, pattern="^kertas_")],
        KOP: [MessageHandler(filters.TEXT & ~filters.COMMAND, kop_handler), CommandHandler("skip", kop_handler)],
        ALAMAT_KOP: [MessageHandler(filters.TEXT & ~filters.COMMAND, alamat_kop_handler), CommandHandler("skip", alamat_kop_handler)],
        JUDUL: [MessageHandler(filters.TEXT & ~filters.COMMAND, judul_handler)],
        TANGGAL: [MessageHandler(filters.TEXT & ~filters.COMMAND, tanggal_handler), CommandHandler("today", tanggal_handler)],
        SALAM_BUKA: [MessageHandler(filters.TEXT & ~filters.COMMAND, salam_buka_handler)],
        ISI: [MessageHandler(filters.TEXT & ~filters.COMMAND, isi_handler)],
        NAMA_TTD: [MessageHandler(filters.TEXT & ~filters.COMMAND, nama_ttd_handler)],
        KONFIRMASI: [CallbackQueryHandler(konfirmasi_callback, pattern="^(buat_surat|batal_surat)$")]
    },
    fallbacks=[CommandHandler("cancel", cancel_surat)],
)

artikel_conv_handler = ConversationHandler(
    entry_points=[CommandHandler("artikel", artikel_start)],
    states={
        ART_JUDUL: [MessageHandler(filters.TEXT & ~filters.COMMAND, art_judul_handler)],
        ART_PENULIS: [MessageHandler(filters.TEXT & ~filters.COMMAND, art_penulis_handler), CommandHandler("skip", art_penulis_handler)],
        ART_ISI: [MessageHandler(filters.TEXT & ~filters.COMMAND, art_isi_handler)],
        ART_KONF: [CallbackQueryHandler(art_konf_callback, pattern="^(buat_artikel|batal_artikel)$")]
    },
    fallbacks=[CommandHandler("cancel", cancel_artikel)],
)

app = ApplicationBuilder().token(TOKEN).build()
app.add_handler(CommandHandler("start", start))
app.add_handler(CommandHandler("scanpdf", scanpdf))
app.add_handler(CommandHandler("clear", clear_photos))
app.add_handler(CommandHandler("kompres", kompres_handler))
app.add_handler(surat_conv_handler)
app.add_handler(artikel_conv_handler)
app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
app.add_handler(MessageHandler(filters.Document.ALL, handle_doc))

print("BOT JALAN - SURAT + ARTIKEL + ARAB")
app.run_polling()
