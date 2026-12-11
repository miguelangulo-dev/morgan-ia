"""
plata_links.py - Links de pago de Banco Plata desde Google Sheets

La hoja (primera pestana) lleva en la fila 1 estos encabezados:
  A: link | B: referencia | C: cliente | D: estado | E: fecha
- Miguel pega links de $PRICE generados en Plata en la columna A (estado vacio o "libre").
- El bot toma el siguiente link libre, escribe referencia/cliente/fecha y estado "asignado".
- Cuando Plata avisa que se pago, Miguel escribe "pagado" en la columna D.
- El bot revisa cada minuto: entrega el PDF y cambia el estado a "entregado".

Variables de entorno:
  PLATA_SHEET_ID   ID de la hoja (lo que va entre /d/ y /edit en la URL)
  GOOGLE_SA_JSON   contenido completo del JSON de la cuenta de servicio de Google
  PLATA_MIN_LIBRES aviso al admin cuando queden menos links libres (default 5)
"""
import os, json, asyncio, logging
from datetime import datetime
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

SHEET_ID = os.getenv("PLATA_SHEET_ID", "")
MIN_LIBRES = int(os.getenv("PLATA_MIN_LIBRES", "5"))
COL_LINK, COL_REF, COL_CLIENTE, COL_ESTADO, COL_FECHA = 1, 2, 3, 4, 5

_lock = asyncio.Lock()   # evita que dos clientes reciban el mismo link
_ws = None

def configured() -> bool:
    return bool(SHEET_ID and os.getenv("GOOGLE_SA_JSON"))

def _sheet():
    global _ws
    if _ws is None:
        import gspread
        creds = json.loads(os.getenv("GOOGLE_SA_JSON", "{}"))
        _ws = gspread.service_account_from_dict(creds).open_by_key(SHEET_ID).sheet1
    return _ws

def _rows():
    """Todas las filas (sin encabezado), completadas a 5 columnas, con su numero de fila."""
    vals = _sheet().get_all_values()[1:]
    return [(i + 2, (r + [""] * 5)[:5]) for i, r in enumerate(vals)]

def _assign_sync(ref: str, phone: str):
    libres = [(n, r) for n, r in _rows()
              if r[0].strip() and not r[1].strip() and r[3].strip().lower() in ("", "libre")]
    if not libres:
        return None, 0
    n, r = libres[0]
    ws = _sheet()
    ws.update(f"B{n}:E{n}", [[ref, f"+{phone}", "asignado",
                              datetime.now(ZoneInfo("America/Mexico_City")).strftime("%Y-%m-%d %H:%M")]])
    return r[0].strip(), len(libres) - 1

async def assign_link(ref: str, phone: str):
    """Regresa (link, libres_restantes). link=None si no hay libres o falla la hoja."""
    async with _lock:
        try:
            return await asyncio.to_thread(_assign_sync, ref, phone)
        except Exception as e:
            logger.error(f"Error asignando link de Plata: {e}", exc_info=True)
            return None, -1

def _paid_sync():
    return [(n, r[1].strip().upper()) for n, r in _rows()
            if r[3].strip().lower() == "pagado" and r[1].strip()]

async def paid_rows():
    """Filas marcadas 'pagado' por Miguel: [(fila, referencia)]."""
    try:
        return await asyncio.to_thread(_paid_sync)
    except Exception as e:
        logger.error(f"Error leyendo hoja de Plata: {e}", exc_info=True)
        return []

async def set_estado(row: int, estado: str):
    try:
        await asyncio.to_thread(lambda: _sheet().update_cell(row, COL_ESTADO, estado))
    except Exception as e:
        logger.error(f"Error actualizando fila {row}: {e}", exc_info=True)
