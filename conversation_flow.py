"""
conversation_flow.py - Reescrito
- Restaura pregunta de LUGAR de nacimiento y agrega GENERO (para reporte)
- Paso obligatorio de TERMINOS antes del pago
- Permiso de uso de datos al inicio de cada lectura (tabla consents, nunca se borra)
- Idioma ES/EN (textos fijos) + contenido de Claude en idioma del usuario
- Clave maestra de admin -> reporte de ventas por WhatsApp
- Tarot en llamada separada (no trunca el JSON)
"""
import os, re, asyncio, logging
from datetime import datetime
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from models import ConversationState, NatalChart, Invoice, Consent
from utils_whatsapp import WhatsAppClient
from agentes_claude_astro import AstroAgent
from pdf_generator import build_natal_chart_pdf
from payment import create_payment_link, spei_reference, spei_instructions, plata_text
import payment
import plata_links
import facturacion as fx

logger = logging.getLogger(__name__)
wa = WhatsAppClient()
astro = AstroAgent()
PRICE_MXN = 89
ADMIN_KEY = os.getenv("MORGANIA_ADMIN_KEY", "")  # se configura en Railway
ADMIN_PHONE = re.sub(r"\D", "", os.getenv("MORGANIA_ADMIN_PHONE", ""))  # quien confirma pagos SPEI
TERMS_URL = "www.sincron-ia.com.mx"
PRIVACY_URL = "www.sincron-ia.com.mx/politica-de-privacidad/"
# Version de los textos aceptados: si cambias el texto de privacidad o terminos, sube la fecha
PRIVACY_VERSION = "2026-12-24"
TERMS_VERSION = "2026-12-24"

# ---------- Textos fijos ES/EN ----------
MSG = {
    "es": {
        "intro1": "🍀 No es casualidad que llegaras aqui... El destino 📜 ya esta escrito en las estrellas💫.\nSoy Morgania 🧙🏻‍♀️, guardiana de los velos del destino 🔮.",
        "offer": ("Tu Lectura Completa por ${p} MXN\n\nTe entrego:\n- 🌙Tu Carta Astral completa\n"
                  "- Afinidades zodiacales\n- Tu signo Celta, Maya, Chino y Egipcio\n"
                  "- 🌎 Posicion de los planetas 🪐 el dia que naciste\n- Horoscopo semanal\n"
                  "- 5 preguntas al destino 📜 con tirada de tarot 🧿 (Si/No + carta)\n\n"
                  "Pagas ${p} MXN solo cuando todo este listo.\n\nAceptas abrir tu destino?"),
        "b_yes": "Si, abrir mi destino", "b_no": "No por ahora", "choose": "Elige tu camino:",
        "later": "Entiendo... las estrellas esperaran✨. Escribe 'hola' cuando estes list@.",
        "privacy": ("Antes de continuar ✋ necesito tu permiso 🫡 para usar tus datos y tener una conexión espiritual 👻. "
                    "Tus datos son secretos 🤫: no se venden ni se comparten con terceros con fines comerciales, "
                    f"y solo se usan para tu lectura, con fines de entretenimiento.\n📃 {PRIVACY_URL}"),
        "b_priv_yes": "Sí, acepto", "b_priv_no": "No acepto",
        "priv_no": "Entiendo ✋, sin tu permiso no puedo abrir tu destino. Escribe 'hola' si cambias de opinión.",
        "ask_name": "Para comenzar, dime tu nombre completo.",
        "short_name": "Ese nombre parece muy corto. Me compartes tu nombre completo?",
        "ask_date": "Gracias, {n}\n\nCual es tu fecha de nacimiento? (Ej: 15/03/1990)",
        "bad_date": "No pude leer esa fecha. Usa DD/MM/AAAA, ej: 15/03/1990",
        "minor": "Lo siento ✋ Morgania solo puede leer el destino de mayores de 18 años. Las estrellas te esperarán 🌙",
        "ask_time": "Y a que hora naciste? ⏳ (Ej: 14:30)\nSi no la sabes, escribe 'no se'.",
        "bad_time": "No pude leer esa hora. Usa HH:MM (24h), ej: 14:30, o escribe 'no se'.",
        "ask_place": "En que ciudad naciste? 📌 (Ej: CDMX, Mexico)\nSi no lo sabes, escribe 'no se'.",
        "ask_gender": "Como te identificas?",
        "g_m": "Masculino", "g_f": "Femenino", "g_x": "Prefiero no decir",
        "ask_q1": ("Ahora la parte sagrada 🔮. Puedes hacer 5 preguntas a tu destino 📜; te respondo Si/No "
                   "con la carta que salio y su simbologia.\n\nPregunta 1 de 5:"),
        "next_q": "🕯️ Tu pregunta ha sido anotada en las runas 📝 y enviada a los arcanos ⚱️.\n\nPregunta {i} de 5:",
        "short_q": "Formulala un poco mas completa. Pregunta {i}?",
        "terms_body": f"He leido y acepto los terminos y condiciones de 📃 {TERMS_URL}",
        "b_accept": "He leido y acepto", "b_cancel": "Cancelar",
        "terms_need": "Necesito que aceptes los terminos para continuar. Escribe 'hola' para reiniciar.",
        "generating": ("Gracias. Sello y guardo tus 5 preguntas en el circulo de proteccion 🧿, dejemos que los arcanos hagan su trabajo 📿.\n"
                       "Generando tu lectura completa... ✨ dame un momento, esto lleva un poco de magia 🔮."),
        "sealed": ("Tu destino esta sellado 📜, {n}.\n\nEres {w} en occidente.\n"
                   "Tus 5 respuestas de tarot ya estan en el PDF.\n\n"
                   "Para recibir tu PDF completo, paga ${p} MXN aqui:\n{u}\n\n"
                   "En cuanto se confirme, te lo envio aqui mismo."),
        "cont": "Deseas continuar?", "b_paid": "Ya pague / Reenviar",
        "proof_ok": "Recibi tu comprobante. En cuanto confirmemos el deposito te envio tu lectura aqui mismo.",
        "err": "Las runas se nublaron un momento ☁️... Intenta de nuevo escribiendo 'hola'.",
        "delivered": "Aqui esta tu destino completo 📜, {n}. 🧙🏻‍♀️ Gracias por confiar en Morgania.",
        "restart": "Escribe 'hola' para comenzar.",
        "send_fail": "No pude enviarte el PDF. Toca 'Ya pague / Reenviar' para intentarlo de nuevo.",
        "inv_ask": "Requieres factura 📃 (CFDI)?",
        "b_inv_yes": "Si, quiero factura", "b_inv_no": "No, gracias",
        "inv_rfc": "Escribe tu RFC (12 o 13 caracteres).",
        "bad_rfc": "Ese RFC no es valido. Revisalo y escribelo de nuevo (ej: PEPJ900315AB1).",
        "inv_name": ("Escribe tu nombre o razon social EXACTAMENTE como aparece en tu Constancia "
                     "de Situacion Fiscal (sin 'S.A. de C.V.' ni similares)."),
        "inv_cp": "📭 Escribe el codigo postal de tu domicilio fiscal (5 digitos).",
        "bad_cp": "El codigo postal 📭 debe tener 5 digitos. Intenta de nuevo.",
        "inv_reg": "Escribe el numero de tu regimen fiscal:\n{r}",
        "bad_reg": "No reconozco ese regimen. Escribe solo el numero de 3 digitos de la lista.",
        "inv_ok": "Listo. Tu factura se esta generando 📃; te la envio aqui en cuanto este timbrada.",
        "inv_no": "Perfecto. Gracias por confiar en Morgania 🧙🏻‍♀️, un producto de Sincronia Tech Developers.",
        "inv_sent": "Aqui esta tu factura. Folio fiscal: {u}",
        "inv_err": ("No pude timbrar tu factura con esos datos. Revisa que coincidan con tu Constancia "
                    "de Situacion Fiscal y escribe 'factura' para capturarlos de nuevo."),
    },
    "en": {
        "intro1": "🍀 It is no coincidence you are here... Your destiny 📜 is written in the stars 💫.\nI am Morgania 🧙🏻‍♀️, keeper of the veils of destiny.",
        "offer": ("Your Full Reading for ${p} MXN\n\nYou get:\n- 🌙 Your complete Natal Chart\n"
                  "- Zodiac affinities\n- Your Celtic, Mayan, Chinese and Egyptian sign\n"
                  "- 🌎 Planetary positions 🪐 on your birth day\n- Weekly horoscope\n"
                  "- 5 questions to your destiny 📜 with a tarot spread 🧿 (Yes/No + card)\n\n"
                  "You pay ${p} MXN only when everything is ready.\n\nDo you accept to open your destiny?"),
        "b_yes": "Yes, open it", "b_no": "Not now", "choose": "Choose your path:",
        "later": "I understand... the stars will wait✨. Type 'hi' when you are ready.",
        "privacy": ("Before we continue ✋, I need your permission 🫡 to use your data to make a spiritual connection 👻. "
                    "Your data is secret 🤫: it is never sold or shared with third parties for commercial purposes, "
                    f"and it's only used for your reading, for entertainment purposes.\n📃 {PRIVACY_URL}"),
        "b_priv_yes": "Yes, I accept", "b_priv_no": "I don't accept",
        "priv_no": "I understand ✋, without your permission I can't open your destiny. Type 'hi' if you change your mind.",
        "ask_name": "To begin, tell me your full name.",
        "short_name": "That name seems too short. Can you share your full name?",
        "ask_date": "Thank you, {n}\n\nWhat is your date of birth? (e.g. 15/03/1990)",
        "bad_date": "I couldn't read that date. Use DD/MM/YYYY, e.g. 15/03/1990",
        "minor": "Sorry ✋ Morgania can only read the destiny of people 18 and older. The stars will wait for you 🌙",
        "ask_time": "And what time were you born? ⏳ (e.g. 14:30)\nIf you don't know, type 'idk'.",
        "bad_time": "I couldn't read that time. Use HH:MM (24h), e.g. 14:30, or type 'idk'.",
        "ask_place": "In which city were you born? 📌 (e.g. Washington, DC)\nIf unknown, type 'idk'.",
        "ask_gender": "How do you identify?",
        "g_m": "Male", "g_f": "Female", "g_x": "Prefer not to say",
        "ask_q1": ("Now the sacred part 🔮. You may ask 5 questions to destiny 📜; I answer Yes/No "
                   "with the card drawn and its symbolism.\n\nQuestion 1 of 5:"),
        "next_q": "🕯️ Noted in runes 📝 and sent to the arcana ⚱️.\n\nQuestion {i} of 5:",
        "short_q": "Make it a bit more complete. Question {i}?",
        "terms_body": f"I have read and accept the terms and conditions of {TERMS_URL}",
        "b_accept": "I read and accept", "b_cancel": "Cancel",
        "terms_need": "I need you to accept the terms to continue. Type 'hi' to restart.",
        "generating": "Thank you. Sealing and storing your 5 questions. Let the arcana do their work 📿.\nGenerating your full reading... one moment, ✨ this takes a little bit of magic 🔮.",
        "sealed": ("Your destiny is sealed 📜, {n}.\n\nYou are {w} in the western zodiac.\n"
                   "Your 5 tarot answers are in the PDF.\n\n"
                   "To receive your full PDF, pay ${p} MXN here:\n{u}\n\n"
                   "As soon as it's confirmed, I'll send it right here."),
        "cont": "Continue?", "b_paid": "I paid / Resend",
        "proof_ok": "I received your receipt. As soon as the deposit is confirmed, I will send your reading right here.",
        "err": "The runes clouded for a moment☁️... Try again by typing 'hi'.",
        "delivered": "Here is your complete destiny 📜, {n}. Thank you for trusting Morgania.",
        "restart": "Type 'hi' to start.",
        "send_fail": "I couldn't send your PDF. Tap 'I paid / Resend' to try again.",
        "inv_ask": "Do you need a Mexican tax invoice 📃 (CFDI)?",
        "b_inv_yes": "Yes, I need it", "b_inv_no": "No, thanks",
        "inv_rfc": "Type your RFC (12 or 13 characters).",
        "bad_rfc": "That RFC is not valid. Please check it and type it again.",
        "inv_name": "Type your name or company name EXACTLY as on your Constancia de Situacion Fiscal.",
        "inv_cp": "📭 Type the zip code of your tax address (5 digits).",
        "bad_cp": "The zip code 📭 must have 5 digits. Try again.",
        "inv_reg": "Type the number of your tax regime:\n{r}",
        "bad_reg": "I don't recognize that regime. Type only the 3-digit number from the list.",
        "inv_ok": "Done. Your invoice is being generated 📃; I'll send it here as soon as it's stamped.",
        "inv_no": "Perfect. Thank you for trusting Morgania 🧙🏻‍♀️, a product by Sincronia Tech Developers.",
        "inv_sent": "Here is your invoice. Fiscal folio: {u}",
        "inv_err": ("I couldn't stamp your invoice with that data. Check it matches your Constancia "
                    "de Situacion Fiscal and type 'factura' to enter it again."),
    },
}

def _detect_lang(text: str) -> str:
    t = f" {(text or '').lower()} "
    en = sum(w in t for w in [" the "," what "," when "," yes "," no "," my "," born ",
                              " love "," will "," should "," hi "," hello "," name "])
    es = sum(w in t for w in [" el "," la "," que "," cuando "," si "," no "," mi "," naci ",
                              " amor "," debo "," hola "," nombre "," soy "])
    return "en" if en > es else "es"

def _sign_short(val, maxlen=20):
    """Extrae solo el nombre del signo (antes del primer punto/salto) y lo recorta.
    El texto largo completo se conserva en interpretation_json para el PDF."""
    if not val:
        return None
    s = str(val).replace("\r", " ").strip()
    for sep in [".", "\n", ",", ":", "-", "("]:
        if sep in s:
            s = s.split(sep, 1)[0].strip()
            break
    return s[:maxlen].strip()

def T(lang, key, **kw):
    s = MSG.get(lang, MSG["es"]).get(key, MSG["es"][key])
    return s.replace("${p}", str(PRICE_MXN)).format(p=PRICE_MXN, **kw) if kw or "{" in s else s

# ---------- Helpers de parseo ----------
def _is_affirmative(t):
    return t.strip().lower() in ["si","sí","s","yes","y","ok","dale","claro","va","quiero","acepto","hi","hola"]

def _is_unknown(t):
    return t.strip().lower() in ["no se","no sé","nose","ns","idk","dont know","don't know","no lo se","-"]

def _parse_date(t):
    m = re.search(r"(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})", t)
    if not m: return None
    d, mth, y = m.groups()
    y = ("19"+y if int(y) > 30 else "20"+y) if len(y) == 2 else y
    try:
        datetime(int(y), int(mth), int(d)); return f"{int(d):02d}/{int(mth):02d}/{y}"
    except ValueError:
        return None

def _parse_time(t):
    m = re.search(r"(\d{1,2}):(\d{2})", t)
    if not m: return None
    h, mi = int(m.group(1)), int(m.group(2))
    return f"{h:02d}:{mi:02d}" if 0 <= h < 24 and 0 <= mi < 60 else None

# ---------- State ----------
async def get_or_create_state(db, phone):
    r = await db.execute(select(ConversationState).where(ConversationState.phone_number == phone))
    st = r.scalar_one_or_none()
    if not st:
        st = ConversationState(phone_number=phone, current_step="MENU", collected_data={})
        db.add(st); await db.commit(); await db.refresh(st)
    return st

async def _registrar_consent(db, state, phone, kind, version, lang):
    """Guarda la aceptacion en la tabla consents (no se borra) y anota su id en la sesion."""
    try:
        c = Consent(phone_number=phone, kind=kind, version=version, lang=lang)
        db.add(c); await db.commit(); await db.refresh(c)
        ids = list((state.collected_data or {}).get("consent_ids") or []) + [c.id]
        await save_state(db, state, data_update={"consent_ids": ids})
    except Exception as e:
        logger.error(f"No pude registrar consentimiento {kind} de {phone}: {e}", exc_info=True)

async def _ligar_consents(db, ids, chart_id, full_name):
    """Liga los consentimientos de esta lectura a la carta y al nombre de quien los dio."""
    try:
        for cid in ids or []:
            c = await db.get(Consent, cid)
            if c:
                c.chart_id, c.full_name = chart_id, full_name
        await db.commit()
    except Exception as e:
        logger.error(f"No pude ligar consentimientos a chart {chart_id}: {e}", exc_info=True)

async def save_state(db, state, step=None, data_update=None):
    if step: state.current_step = step
    if data_update:
        merged = dict(state.collected_data or {}); merged.update(data_update)
        state.collected_data = merged
    state.updated_at = datetime.utcnow()
    await db.commit()

# ---------- Reporte admin ----------
async def _build_admin_report(db) -> str:
    total = (await db.execute(select(func.count()).select_from(NatalChart)
             .where(NatalChart.payment_status == "paid"))).scalar() or 0
    gen = (await db.execute(select(NatalChart.gender, func.count())
           .where(NatalChart.payment_status == "paid").group_by(NatalChart.gender))).all()
    sig = (await db.execute(select(NatalChart.zodiac_western, func.count())
           .where(NatalChart.payment_status == "paid").group_by(NatalChart.zodiac_western))).all()
    today = datetime.utcnow().date()
    hoy = (await db.execute(select(func.count()).select_from(NatalChart)
           .where(NatalChart.payment_status == "paid",
                  NatalChart.created_at >= datetime.combine(today, datetime.min.time())))).scalar() or 0
    pct = lambda n: f"{(n*100//total) if total else 0}%"
    out = [f"REPORTE MORGAN-IA", f"Ventas totales: {total}  (${total*PRICE_MXN} MXN)", f"Ventas hoy: {hoy}", "", "Por genero:"]
    out += [f"  {g or 'N/D'}: {c} ({pct(c)})" for g, c in gen] or ["  (sin datos)"]
    out += ["", "Por signo:"]
    out += [f"  {s or 'N/D'}: {c} ({pct(c)})" for s, c in sorted(sig, key=lambda x: -x[1])] or ["  (sin datos)"]
    return "\n".join(out)

# ---------- Flujo principal ----------
async def handle_incoming_text(db, phone, text):
    text_clean = (text or "").strip()

    # Clave maestra (admin) - antes de todo
    if ADMIN_KEY and text_clean == ADMIN_KEY:
        try:
            rep = await _build_admin_report(db)
        except Exception as e:
            logger.error(f"Error reporte admin: {e}", exc_info=True); rep = "No pude generar el reporte."
        await wa.send_text(phone, rep); return

    # Admin confirma un pago SPEI: "pago MG1A2B3C"
    m = re.fullmatch(r"(?i)pago\s+(MG[0-9A-F]{6})", text_clean)
    if m and _is_admin(phone):
        await _confirmar_pago_spei(db, phone, m.group(1).upper()); return

    state = await get_or_create_state(db, phone)
    step = state.current_step
    data = state.collected_data or {}
    lang = data.get("lang", "es")

    # Un saludo reinicia el flujo desde CUALQUIER estado (menos mientras se genera),
    # asi no hay que escribir 'hola' dos veces cuando queda una sesion vieja colgada.
    if text_clean.lower() in {"hola", "hi", "hello", "buenas", "hey", "menu", "inicio", "start"} \
       and step != "GENERATING":
        step = "MENU"

    if step == "MENU":
        lang = _detect_lang(text_clean)
        await save_state(db, state, data_update={"lang": lang})
        await wa.send_text(phone, T(lang, "intro1"))
        await wa.send_buttons(phone, T(lang, "privacy"),
            buttons=[{"id":"acepto_privacidad","title":T(lang,"b_priv_yes")},
                     {"id":"no_acepto_privacidad","title":T(lang,"b_priv_no")}])
        await save_state(db, state, step="AWAITING_PRIVACY", data_update={"consent_ids": []}); return

    if step == "AWAITING_PRIVACY":
        if text_clean == "acepto_privacidad" or _is_affirmative(text_clean):
            await _registrar_consent(db, state, phone, "privacidad", PRIVACY_VERSION, lang)
            await wa.send_text(phone, T(lang, "offer"))
            await wa.send_buttons(phone, T(lang, "choose"),
                buttons=[{"id":"quiero_carta","title":T(lang,"b_yes")},{"id":"no_gracias","title":T(lang,"b_no")}])
            await save_state(db, state, step="AWAITING_SERVICE_CONFIRM")
        else:
            await wa.send_text(phone, T(lang, "priv_no")); await save_state(db, state, step="MENU")
        return

    if step == "AWAITING_SERVICE_CONFIRM":
        if _is_affirmative(text_clean):
            await wa.send_text(phone, T(lang, "ask_name"))
            await save_state(db, state, step="AWAITING_FULL_NAME")
        else:
            await wa.send_text(phone, T(lang, "later")); await save_state(db, state, step="MENU")
        return

    if step == "AWAITING_FULL_NAME":
        if len(text_clean) < 3:
            await wa.send_text(phone, T(lang, "short_name")); return
        await save_state(db, state, step="AWAITING_BIRTH_DATE", data_update={"full_name": text_clean})
        await wa.send_text(phone, T(lang, "ask_date", n=text_clean.split()[0])); return

    if step == "AWAITING_BIRTH_DATE":
        bd = _parse_date(text_clean)
        if not bd:
            await wa.send_text(phone, T(lang, "bad_date")); return
        dd, mm, yy = map(int, bd.split("/"))
        hoy = datetime.utcnow().date()
        edad = hoy.year - yy - ((hoy.month, hoy.day) < (mm, dd))
        if edad < 0:
            await wa.send_text(phone, T(lang, "bad_date")); return
        if edad < 18:
            await wa.send_text(phone, T(lang, "minor"))
            await save_state(db, state, step="MENU", data_update={"full_name": None}); return
        await save_state(db, state, step="AWAITING_BIRTH_TIME", data_update={"birth_date": bd})
        await wa.send_text(phone, T(lang, "ask_time")); return

    if step == "AWAITING_BIRTH_TIME":
        bt = None
        if not _is_unknown(text_clean):
            bt = _parse_time(text_clean)
            if bt is None:
                await wa.send_text(phone, T(lang, "bad_time")); return
        await save_state(db, state, step="AWAITING_BIRTH_PLACE", data_update={"birth_time": bt})
        await wa.send_text(phone, T(lang, "ask_place")); return

    if step == "AWAITING_BIRTH_PLACE":
        place = None if _is_unknown(text_clean) else text_clean
        await save_state(db, state, step="AWAITING_GENDER", data_update={"birth_place": place})
        await wa.send_buttons(phone, T(lang, "ask_gender"),
            buttons=[{"id":"genero_m","title":T(lang,"g_m")},
                     {"id":"genero_f","title":T(lang,"g_f")},
                     {"id":"genero_x","title":T(lang,"g_x")}])
        return

    if step == "AWAITING_GENDER":
        gmap = {"genero_m":T(lang,"g_m"),"genero_f":T(lang,"g_f"),"genero_x":T(lang,"g_x")}
        gender = gmap.get(text_clean, text_clean)
        await save_state(db, state, step="AWAITING_Q1", data_update={"birth_gender": gender})
        await wa.send_text(phone, T(lang, "ask_q1")); return

    if step in ["AWAITING_Q1","AWAITING_Q2","AWAITING_Q3","AWAITING_Q4","AWAITING_Q5"]:
        n = int(step[-1])
        if len(text_clean) < 5:
            await wa.send_text(phone, T(lang, "short_q", i=n)); return
        if n < 5:
            await save_state(db, state, step=f"AWAITING_Q{n+1}", data_update={f"q{n}": text_clean})
            await wa.send_text(phone, T(lang, "next_q", i=n+1))
        else:
            await save_state(db, state, step="AWAITING_TERMS", data_update={"q5": text_clean})
            await wa.send_buttons(phone, T(lang, "terms_body"),
                buttons=[{"id":"acepto_terminos","title":T(lang,"b_accept")},
                         {"id":"cancelar_compra","title":T(lang,"b_cancel")}])
        return

    if step == "AWAITING_TERMS":
        if text_clean == "acepto_terminos" or _is_affirmative(text_clean):
            await _registrar_consent(db, state, phone, "terminos", TERMS_VERSION, lang)
            await save_state(db, state, step="GENERATING",
                             data_update={"terms_accepted": True,
                                          "terms_accepted_at": datetime.utcnow().isoformat()})
            await wa.send_text(phone, T(lang, "generating"))
            await _generate_and_prepare_payment(db, state, phone)
        else:
            await wa.send_text(phone, T(lang, "terms_need")); await save_state(db, state, step="MENU")
        return

    if step == "GENERATING":
        # Ya se esta generando la lectura (2 llamadas a Claude + PDF, 30-60s).
        # Meta reintenta el webhook si no respondemos rapido: ignoramos los
        # reintentos para no generar carta ni link por duplicado.
        return

    if step == "AWAITING_PAYMENT":
        url = data.get("payment_url", "")
        if url:
            await wa.send_text(phone, url)
            await wa.send_buttons(phone, T(lang, "cont"),
                buttons=[{"id":"reenviar_link","title":T(lang,"b_paid")},
                         {"id":"cancelar_compra","title":T(lang,"b_cancel")}])
        else:
            await save_state(db, state, step="MENU"); await wa.send_text(phone, T(lang, "restart"))
        return

    # ---------- Factura (solo ladas +52) ----------
    if text_clean.lower() == "factura" and step == "COMPLETED" and fx.es_mexico(phone) \
       and data.get("chart_id"):
        ex = (await db.execute(select(Invoice).where(Invoice.chart_id == data["chart_id"]))).scalar_one_or_none()
        if ex and ex.status in ("timbrada", "pendiente_pac"):
            await wa.send_text(phone, T(lang, "inv_ok")); return
        await save_state(db, state, step="AWAITING_INV_RFC")
        await wa.send_text(phone, T(lang, "inv_rfc")); return

    if step == "AWAITING_INVOICE_Q":
        chart = await _chart_from_state(db, data)
        if not chart:
            await save_state(db, state, step="MENU"); await wa.send_text(phone, T(lang, "restart")); return
        if text_clean == "factura_si" or _is_affirmative(text_clean):
            await save_state(db, state, step="AWAITING_INV_RFC")
            await wa.send_text(phone, T(lang, "inv_rfc"))
        else:
            await fx.facturar(db, chart, "global", total=PRICE_MXN)
            await save_state(db, state, step="COMPLETED")
            await wa.send_text(phone, T(lang, "inv_no"))
        return

    if step == "AWAITING_INV_RFC":
        rfc = fx.validar_rfc(text_clean)
        if not rfc:
            await wa.send_text(phone, T(lang, "bad_rfc")); return
        await save_state(db, state, step="AWAITING_INV_NAME", data_update={"inv_rfc": rfc})
        await wa.send_text(phone, T(lang, "inv_name")); return

    if step == "AWAITING_INV_NAME":
        if len(text_clean) < 3:
            await wa.send_text(phone, T(lang, "inv_name")); return
        await save_state(db, state, step="AWAITING_INV_CP", data_update={"inv_nombre": text_clean})
        await wa.send_text(phone, T(lang, "inv_cp")); return

    if step == "AWAITING_INV_CP":
        cp = fx.validar_cp(text_clean)
        if not cp:
            await wa.send_text(phone, T(lang, "bad_cp")); return
        await save_state(db, state, step="AWAITING_INV_REG", data_update={"inv_cp": cp})
        await wa.send_text(phone, T(lang, "inv_reg", r=fx.lista_regimenes())); return

    if step == "AWAITING_INV_REG":
        reg = fx.validar_regimen(text_clean)
        if not reg:
            await wa.send_text(phone, T(lang, "bad_reg")); return
        chart = await _chart_from_state(db, data)
        if chart:
            receptor = fx.receptor_nacional(data.get("inv_rfc"), data.get("inv_nombre"),
                                            data.get("inv_cp"), reg)
            await save_state(db, state, step="COMPLETED")
            await wa.send_text(phone, T(lang, "inv_ok"))
            inv = await fx.facturar(db, chart, "nacional", receptor=receptor, total=PRICE_MXN)
            await _enviar_factura(db, phone, lang, inv)
            return
        await save_state(db, state, step="COMPLETED")
        await wa.send_text(phone, T(lang, "restart")); return

    # COMPLETED u otros
    await save_state(db, state, step="MENU"); await wa.send_text(phone, T(lang, "restart"))

async def _enviar_factura(db, phone, lang, inv):
    """Manda PDF y XML por WhatsApp. Si fallo el timbrado nacional, avisa y borra el
    registro para que el cliente pueda recapturar con 'factura'."""
    try:
        if not inv:
            return
        files = getattr(inv, "_files", None) or {}
        if inv.status == "timbrada" and files.get("pdf"):
            base = f"/tmp/factura_{inv.uuid_sat or inv.id}"
            pdf = await fx.descargar(files["pdf"], base + ".pdf")
            await wa.send_document(phone, pdf, caption=T(lang, "inv_sent", u=inv.uuid_sat or ""),
                                   filename=f"Factura_{(inv.uuid_sat or '')[:8]}.pdf")
            if files.get("xml"):
                # WhatsApp no acepta .xml: se sube como texto y llega con nombre .xml
                xml = await fx.descargar(files["xml"], base + ".txt")
                await wa.send_document(phone, xml, caption="",
                                       filename=f"Factura_{(inv.uuid_sat or '')[:8]}.xml")
        elif inv.status == "error" and inv.tipo == "nacional":
            logger.error(f"Factura rechazada {inv.id}: {inv.error}")
            await db.delete(inv); await db.commit()
            await wa.send_text(phone, T(lang, "inv_err"))
    except Exception as e:
        logger.error(f"Error enviando factura: {e}", exc_info=True)

async def _chart_from_state(db, data):
    cid = (data or {}).get("chart_id")
    if not cid:
        return None
    r = await db.execute(select(NatalChart).where(NatalChart.id == cid))
    return r.scalar_one_or_none()

async def handle_button_reply(db, phone, button_id):
    if button_id == "cancelar_compra":
        r = await db.execute(select(ConversationState).where(ConversationState.phone_number == phone))
        st = r.scalar_one_or_none()
        lang = (st.collected_data or {}).get("lang","es") if st else "es"
        if st: await save_state(db, st, step="MENU", data_update={})
        await wa.send_text(phone, T(lang, "later")); return
    if button_id == "reenviar_link":
        r = await db.execute(select(ConversationState).where(ConversationState.phone_number == phone))
        st = r.scalar_one_or_none()
        d = (st.collected_data or {}) if st else {}
        lang = d.get("lang", "es")
        # Anti-doble-toque: ignora repeticiones dentro de 15s (evita triple link)
        now = datetime.utcnow()
        last = d.get("last_resend_at")
        if last:
            try:
                if (now - datetime.fromisoformat(last)).total_seconds() < 15:
                    return
            except Exception:
                pass
        # Si el pago ya se confirmo, entrega el PDF en vez de reenviar el link
        chart_id = d.get("chart_id")
        if chart_id:
            cr = await db.execute(select(NatalChart).where(NatalChart.id == chart_id))
            chart = cr.scalar_one_or_none()
            if chart and chart.payment_status == "paid":
                if st: await save_state(db, st, data_update={"last_resend_at": now.isoformat()})
                if not getattr(chart, "delivered", False):
                    await deliver_paid_chart(db, chart)
                return
        # Aun no pagado: reenvia el link UNA sola vez (sin botones, para no duplicar)
        if st: await save_state(db, st, data_update={"last_resend_at": now.isoformat()})
        url = d.get("payment_url", "")
        await wa.send_text(phone, url or T(lang, "restart")); return
    mapping = {"quiero_carta":"si","no_gracias":"no",
               "genero_m":"genero_m","genero_f":"genero_f","genero_x":"genero_x",
               "acepto_terminos":"acepto_terminos",
               "acepto_privacidad":"acepto_privacidad","no_acepto_privacidad":"no_acepto_privacidad",
               "factura_si":"factura_si","factura_no":"factura_no"}
    await handle_incoming_text(db, phone, mapping.get(button_id, button_id))

# Compat: main.py llama handle_button_click en algunas versiones
async def handle_button_click(db, phone, button_id):
    return await handle_button_reply(db, phone, button_id)

async def _generate_and_prepare_payment(db, state, phone):
    data = state.collected_data or {}
    lang = data.get("lang","es")
    full_name = data.get("full_name"); birth_date = data.get("birth_date")
    birth_time = data.get("birth_time"); birth_place = data.get("birth_place")
    gender = data.get("birth_gender")
    questions = [data.get(f"q{i}") for i in range(1,6) if data.get(f"q{i}")]
    try:
        if birth_time:
            reading = await astro.generate_natal_chart_complete(
                birth_date, birth_time, birth_location=birth_place, gender=gender, lang=lang)
        else:
            reading = await astro.generate_natal_chart_simple(
                birth_date, birth_place=birth_place, gender=gender, lang=lang)
        if not reading:
            raise ValueError("Claude no devolvio lectura valida")
        reading["birth_place"] = birth_place or "No especificado"
        reading["birth_gender"] = gender or "No especificado"
        reading["lang"] = lang

        if questions:
            tarot = await astro.generate_tarot_reading(questions, lang=lang)
            if tarot and tarot.get("readings"):
                reading["tarot_readings"] = tarot["readings"]
                if tarot.get("overall_message"):
                    reading["overall_message"] = tarot["overall_message"]

        pdf_path, cover_used = await asyncio.to_thread(
            build_natal_chart_pdf, full_name, birth_date, birth_time, reading)

        chart = NatalChart(
            phone_number=phone, full_name=full_name, birth_date=birth_date, birth_time=birth_time,
            birth_place=birth_place, gender=gender,
            zodiac_western=_sign_short(reading.get("zodiac_western"), 20),
            zodiac_chinese=_sign_short(reading.get("zodiac_chinese"), 50),
            zodiac_celtic=_sign_short(reading.get("zodiac_celtic"), 50),
            zodiac_mayan=_sign_short(reading.get("zodiac_mayan"), 50),
            zodiac_egyptian=_sign_short(reading.get("zodiac_egyptian"), 50),
            interpretation_json=reading, cover_used=cover_used, pdf_path=pdf_path,
            pdf_ready=True, payment_status="pending")
        db.add(chart); await db.commit(); await db.refresh(chart)
        await _ligar_consents(db, data.get("consent_ids"), chart.id, full_name)

        payment_url = await _payment_text(phone, chart.id, full_name, lang)
        await save_state(db, state, step="AWAITING_PAYMENT",
                         data_update={"chart_id": chart.id, "payment_url": payment_url})
        await wa.send_text(phone, T(lang, "sealed",
                           n=(full_name or "").split()[0], w=_sign_short(reading.get("zodiac_western","")) or "", u=payment_url))
        await wa.send_buttons(phone, T(lang, "cont"),
            buttons=[{"id":"reenviar_link","title":T(lang,"b_paid")},
                     {"id":"cancelar_compra","title":T(lang,"b_cancel")}])
    except Exception as e:
        logger.error(f"Error generando: {e}", exc_info=True)
        await wa.send_text(phone, T(lang, "err")); await save_state(db, state, step="MENU")

# ---------- Pago por SPEI (confirmacion manual) ----------
def _is_admin(phone):
    p = re.sub(r"\D", "", phone or "")
    return bool(ADMIN_PHONE) and p[-10:] == ADMIN_PHONE[-10:]

async def handle_payment_proof(db, phone):
    """El cliente manda foto o PDF del comprobante: se le confirma y se avisa al admin."""
    r = await db.execute(select(ConversationState).where(ConversationState.phone_number == phone))
    st = r.scalar_one_or_none()
    d = (st.collected_data or {}) if st else {}
    lang = d.get("lang", "es")
    if not st or st.current_step != "AWAITING_PAYMENT" or not d.get("chart_id"):
        return
    ref = spei_reference(d["chart_id"])
    await wa.send_text(phone, T(lang, "proof_ok"))
    if ADMIN_PHONE:
        await wa.send_text(ADMIN_PHONE,
            f"Comprobante recibido\nCliente: +{phone}\nReferencia: {ref}\nMonto: ${PRICE_MXN} MXN\n\n"
            f"Verifica el deposito en tu banco y responde:\npago {ref}")

async def _payment_text(phone, chart_id, full_name, lang):
    """Texto de pago segun PAYMENT_MODE. En 'plata' toma un link libre de la hoja;
    si no hay, cae a SPEI y avisa al admin."""
    if payment.PAYMENT_MODE == "plata" and plata_links.configured():
        link, libres = await plata_links.assign_link(spei_reference(chart_id), phone)
        if link:
            if 0 <= libres < plata_links.MIN_LIBRES and ADMIN_PHONE:
                await wa.send_text(ADMIN_PHONE, f"Quedan {libres} links de Plata libres en la hoja. Genera mas.")
            return plata_text(link, chart_id, lang)
        if ADMIN_PHONE:
            await wa.send_text(ADMIN_PHONE, "No hay links de Plata libres (o fallo la hoja). "
                               f"Al cliente +{phone} se le dieron datos SPEI.")
        return spei_instructions(chart_id, PRICE_MXN, lang)
    return await create_payment_link(amount_mxn=PRICE_MXN, reference_id=chart_id,
        description=f"Carta Astral + 5 Tarot - {full_name}", lang=lang)

async def _find_pending_chart(db, ref):
    prefix = ref[2:].lower()
    r = await db.execute(select(NatalChart).where(NatalChart.id.like(f"{prefix}%"))
                         .order_by(NatalChart.created_at.desc()))
    return next((c for c in r.scalars().all() if not c.delivered), None)

async def check_plata_payments(db):
    """Cada minuto: filas marcadas 'pagado' en la hoja -> entrega PDF y marca 'entregado'."""
    for row, ref in await plata_links.paid_rows():
        chart = await _find_pending_chart(db, ref)
        if not chart:
            await plata_links.set_estado(row, "no encontrado"); continue
        await deliver_paid_chart(db, chart)
        await plata_links.set_estado(row, "entregado" if chart.delivered else "error envio")
        if ADMIN_PHONE:
            await wa.send_text(ADMIN_PHONE, f"{ref}: {'entregado' if chart.delivered else 'pagado, PDF no enviado'}"
                                            f". Cliente +{chart.phone_number}")

async def _confirmar_pago_spei(db, admin_phone, ref):
    chart = await _find_pending_chart(db, ref)
    if not chart:
        await wa.send_text(admin_phone, f"No encontre una carta pendiente con {ref}."); return
    await deliver_paid_chart(db, chart)
    estado = "entregado" if chart.delivered else "pagado, pero el PDF no se pudo enviar (el cliente puede tocar Reenviar)"
    await wa.send_text(admin_phone, f"{ref}: {estado}. Cliente +{chart.phone_number}")

async def deliver_paid_chart(db, chart):
    chart.payment_status = "paid"; await db.commit()
    r = await db.execute(select(ConversationState).where(ConversationState.phone_number == chart.phone_number))
    st = r.scalar_one_or_none()
    lang = (st.collected_data or {}).get("lang","es") if st else "es"
    # Railway borra los PDF en cada redeploy: si ya no existe, se regenera con los datos guardados
    if not chart.pdf_path or not os.path.exists(chart.pdf_path):
        try:
            chart.pdf_path, _ = await asyncio.to_thread(
                build_natal_chart_pdf, chart.full_name, chart.birth_date, chart.birth_time,
                chart.interpretation_json or {})
            await db.commit()
            logger.info(f"PDF regenerado para chart {chart.id}")
        except Exception as e:
            logger.error(f"No pude regenerar PDF {chart.id}: {e}", exc_info=True)
    r = await wa.send_document(chart.phone_number, chart.pdf_path or "",
        caption=T(lang, "delivered", n=(chart.full_name or "").split()[0]),
        filename="Morgan-IA.pdf")
    if r is None or getattr(r, "status_code", 0) != 200:
        # No se marca entregado: el cliente puede tocar "Ya pague / Reenviar"
        logger.error(f"WhatsApp no entrego el PDF de chart {chart.id}")
        await wa.send_buttons(chart.phone_number, T(lang, "send_fail"),
            buttons=[{"id":"reenviar_link","title":T(lang,"b_paid")}])
        return
    chart.delivered = True; await db.commit()
    if st: await save_state(db, st, step="COMPLETED")

    # Factura: +52 pregunta; otras ladas se factura en automatico a XEXX010101000
    try:
        if fx.es_mexico(chart.phone_number):
            if st: await save_state(db, st, step="AWAITING_INVOICE_Q")
            await wa.send_buttons(chart.phone_number, T(lang, "inv_ask"),
                buttons=[{"id":"factura_si","title":T(lang,"b_inv_yes")},
                         {"id":"factura_no","title":T(lang,"b_inv_no")}])
        else:
            inv = await fx.facturar(db, chart, "extranjero", total=PRICE_MXN)
            await _enviar_factura(db, chart.phone_number, lang, inv)
    except Exception as e:
        logger.error(f"Error en paso de factura: {e}", exc_info=True)
