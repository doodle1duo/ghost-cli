import asyncio
import atexit
import base64
import ctypes
import ctypes.wintypes
import io
import os
from pathlib import Path
import tempfile
import threading
import tkinter as tk
from typing import Callable, List, Optional

import mss
import numpy as np
import pyautogui
import pygetwindow as gw
from PIL import Image, ImageDraw, ImageFont

# Seguridad de PyAutoGUI: mover a la esquina superior izquierda aborta si falla algo
pyautogui.FAILSAFE = True
pyautogui.PAUSE = 0.05

# Ancho máximo de la imagen que se envía al modelo. En pantallas de hasta
# 1920 px se envía 1:1 para que las coordenadas de la imagen coincidan con
# las de la pantalla y el modelo no tenga que escalar nada.
MAX_SCREENSHOT_WIDTH = 1920


def encode_screenshot_jpeg(
    img: Image.Image, max_width: int = MAX_SCREENSHOT_WIDTH
) -> tuple[tuple[int, int], str]:
    """Codifica una captura en JPEG y devuelve (tamaño_enviado, base64).

    Solo reduce si supera ``max_width``, conservando la proporción exacta
    (redondeo, no truncado) para no deformar la resolución vertical.
    """
    orig_w, orig_h = img.size
    preview = img
    if max_width and orig_w > max_width:
        ratio = max_width / float(orig_w)
        preview = img.resize(
            (max_width, max(1, int(round(orig_h * ratio)))),
            Image.Resampling.LANCZOS,
        )
    buf = io.BytesIO()
    preview.save(buf, format="JPEG", quality=85)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return preview.size, b64


# ==========================================
# 1. GESTOR DE CURSOR DEL SISTEMA (WINDOWS)
# ==========================================

class SystemCursorManager:
    """
    Cambia el cursor del sistema en Windows mientras la IA controla la PC
    y lo restaura limpiamente al finalizar o al cerrar la aplicación.
    """
    OCR_NORMAL = 32512
    OCR_IBEAM = 32513
    OCR_HAND = 32649
    SPI_SETCURSORS = 0x0057

    def __init__(self):
        self._active = False
        self._lock = threading.Lock()
        self._cur_file_path: Optional[str] = None
        atexit.register(self.restore)

    CURSOR_SIZE = 64

    def _build_cursor_image(self, size: int = CURSOR_SIZE) -> Image.Image:
        """Dibuja el cursor circular cian-azul con degradado y volumen 3D."""
        from PIL import ImageChops, ImageFilter

        hi = 256

        # Silueta: cuerpo circular grande + punta redondeada arriba a la izquierda.
        mask = Image.new("L", (hi, hi), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse((32, 32, 240, 240), fill=255)
        md.polygon([(20, 16), (124, 72), (72, 124)], fill=255)

        # Suaviza la punta y las uniones para que todo el cursor sea más redondo.
        mask = mask.filter(ImageFilter.GaussianBlur(2.6))
        mask = mask.point(lambda p: 255 if p >= 128 else 0)

        # Degradado diagonal celeste -> azul profundo.
        yy, xx = np.mgrid[0:hi, 0:hi].astype(np.float32)
        t = np.clip((xx + yy) / (2.0 * (hi - 1)), 0.0, 1.0) ** 1.35
        c_top = np.array([160, 250, 255], dtype=np.float32)     # celeste claro
        c_bottom = np.array([37, 99, 235], dtype=np.float32)    # azul
        rgb = c_top * (1.0 - t[..., None]) + c_bottom * t[..., None]

        # Sombra radial hacia los bordes para dar volumen de esfera.
        cx, cy = 112.0, 112.0
        dist = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / 175.0
        shade = np.clip(1.0 - 0.30 * dist, 0.70, 1.0)
        rgb *= shade[..., None]

        arr = np.zeros((hi, hi, 4), dtype=np.uint8)
        arr[..., :3] = np.clip(rgb, 0, 255).astype(np.uint8)
        arr[..., 3] = np.asarray(mask, dtype=np.uint8)
        img = Image.fromarray(arr, "RGBA")

        # Halo exterior cian/azul suave.
        glow = mask.filter(ImageFilter.GaussianBlur(9))
        glow_layer = Image.new("RGBA", (hi, hi), (34, 211, 238, 0))
        glow_layer.putalpha(glow.point(lambda p: int(p * 0.42)))
        img = Image.alpha_composite(glow_layer, img)

        # Borde interior azul oscuro para definición sobre fondos claros.
        eroded = mask.filter(ImageFilter.MinFilter(9))
        border = ImageChops.subtract(mask, eroded)
        border_layer = Image.new("RGBA", (hi, hi), (7, 38, 76, 255))
        border_layer.putalpha(border.point(lambda p: int(p * 0.95)))
        img = Image.alpha_composite(img, border_layer)

        # Filo celeste interior que refuerza el aspecto redondeado.
        inner_rim = ImageChops.subtract(
            mask.filter(ImageFilter.MinFilter(13)),
            mask.filter(ImageFilter.MinFilter(17)),
        )
        rim_layer = Image.new("RGBA", (hi, hi), (186, 252, 255, 255))
        rim_layer.putalpha(inner_rim.point(lambda p: int(p * 0.55)))
        img = Image.alpha_composite(img, rim_layer)

        # Reflejo especular blanco en la zona superior izquierda.
        spec = Image.new("L", (hi, hi), 0)
        sd = ImageDraw.Draw(spec)
        sd.ellipse((76, 70, 150, 116), fill=190)
        sd.ellipse((96, 82, 122, 98), fill=230)
        spec = spec.filter(ImageFilter.GaussianBlur(5))
        spec = ImageChops.multiply(spec, mask)
        spec_layer = Image.new("RGBA", (hi, hi), (255, 255, 255, 255))
        spec_layer.putalpha(spec)
        img = Image.alpha_composite(img, spec_layer)

        # Sombra azulada en la parte inferior derecha.
        shade_mask = Image.new("L", (hi, hi), 0)
        ImageDraw.Draw(shade_mask).ellipse((120, 130, 250, 250), fill=120)
        shade_mask = shade_mask.filter(ImageFilter.GaussianBlur(12))
        shade_mask = ImageChops.multiply(shade_mask, mask)
        shade_layer = Image.new("RGBA", (hi, hi), (6, 24, 72, 0))
        shade_layer.putalpha(shade_mask)
        img = Image.alpha_composite(img, shade_layer)

        return img.resize((size, size), Image.Resampling.LANCZOS)

    def _create_neon_cursor_file(self) -> str:
        """Genera un .cur circular cian-azul, más grande y redondeado."""
        if self._cur_file_path and os.path.exists(self._cur_file_path):
            return self._cur_file_path

        size = self.CURSOR_SIZE
        img_final = self._build_cursor_image(size)

        # Construir formato binario .CUR (hotspot en la punta superior izquierda)
        png_buf = io.BytesIO()
        img_final.save(png_buf, format="PNG")
        png_data = png_buf.getvalue()

        # La punta está en (20, 16) sobre el lienzo de 256 px.
        hot_x = (20 * size + 128) // 256
        hot_y = (16 * size + 128) // 256

        # ICONDIR header: reserved(2)=0, type(2)=2 (CUR), count(2)=1
        header = (0).to_bytes(2, "little") + (2).to_bytes(2, "little") + (1).to_bytes(2, "little")
        # ICONDIRENTRY: width(1), height(1), colorCount(1)=0, reserved(1)=0,
        #               hotspotX(2), hotspotY(2), bytesInRes(4), imageOffset(4)=22
        entry = (
            bytes([size, size, 0, 0])
            + hot_x.to_bytes(2, "little")
            + hot_y.to_bytes(2, "little")
            + len(png_data).to_bytes(4, "little")
            + (22).to_bytes(4, "little")
        )
        cur_bytes = header + entry + png_data

        fd, path = tempfile.mkstemp(prefix="ghost_cursor_", suffix=".cur")
        with os.fdopen(fd, "wb") as f:
            f.write(cur_bytes)
        self._cur_file_path = path
        return path

    def activate(self):
        """Aplica el cursor neón de Ghost AI en Windows."""
        with self._lock:
            if self._active or os.name != "nt":
                return
            try:
                user32 = ctypes.windll.user32
                cur_path = self._create_neon_cursor_file()
                for target_id in (self.OCR_NORMAL, self.OCR_HAND):
                    h_cur = user32.LoadCursorFromFileW(cur_path)
                    if h_cur:
                        user32.SetSystemCursor(h_cur, target_id)
                self._active = True
            except Exception:
                pass

    def restore(self):
        """Restaura los cursores originales del sistema en Windows."""
        with self._lock:
            if not self._active or os.name != "nt":
                return
            try:
                ctypes.windll.user32.SystemParametersInfoW(self.SPI_SETCURSORS, 0, None, 0)
            except Exception:
                pass
            finally:
                self._active = False


# ==========================================
# 2. OVERLAY DE BORDES ARCOÍRIS (GLOW + ALPHA)
# ==========================================

class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", ctypes.wintypes.DWORD),
        ("biWidth", ctypes.wintypes.LONG),
        ("biHeight", ctypes.wintypes.LONG),
        ("biPlanes", ctypes.wintypes.WORD),
        ("biBitCount", ctypes.wintypes.WORD),
        ("biCompression", ctypes.wintypes.DWORD),
        ("biSizeImage", ctypes.wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.wintypes.LONG),
        ("biYPelsPerMeter", ctypes.wintypes.LONG),
        ("biClrUsed", ctypes.wintypes.DWORD),
        ("biClrImportant", ctypes.wintypes.DWORD),
    ]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class ScreenGlowOverlay:
    """
    Ventana transparente click-through a pantalla completa con per-pixel alpha
    (UpdateLayeredWindow) cuyos bordes muestran un arcoíris suave y lento
    con degradado real de transparencia hacia el interior de la pantalla.
    """
    WS_EX_LAYERED = 0x00080000
    WS_EX_TRANSPARENT = 0x00000020
    WS_EX_TOPMOST = 0x00000008
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_NOACTIVATE = 0x08000000
    WS_POPUP = 0x80000000
    SW_HIDE = 0
    SW_SHOWNA = 8
    HWND_TOPMOST = -1
    SWP_NOMOVE = 0x0002
    SWP_NOSIZE = 0x0001
    SWP_NOACTIVATE = 0x0010
    ULW_ALPHA = 0x00000002

    BORDER_WIDTH = 48  # Ancho del halo degradado en píxeles

    def __init__(self, master: tk.Misc):
        self.master = master
        self._hwnd: Optional[int] = None
        self._active = False
        self._anim_job: Optional[str] = None
        self._phase = 0.0
        self._width = master.winfo_screenwidth()
        self._height = master.winfo_screenheight()

        # Recursos GDI reutilizables para UpdateLayeredWindow
        self._hdc_screen = None
        self._hdc_mem = None
        self._hbitmap = None
        self._old_bitmap = None
        self._bits_ptr = ctypes.c_void_p()

        # Buffers precalculados de NumPy para el arcoíris suave
        self._by: Optional[np.ndarray] = None
        self._bx: Optional[np.ndarray] = None
        self._alpha_f: Optional[np.ndarray] = None
        self._hue_base: Optional[np.ndarray] = None
        self._frame_bgra: Optional[np.ndarray] = None
        self._pill_bgra: Optional[np.ndarray] = None
        self._pill_pos = (0, 0, 0, 0)

    def _prepare_buffers(self):
        w, h = self._width, self._height
        bw = self.BORDER_WIDTH

        ys = np.arange(h, dtype=np.float32)[:, None]
        xs = np.arange(w, dtype=np.float32)[None, :]
        mask = (ys < bw) | (ys >= h - bw) | (xs < bw) | (xs >= w - bw)

        by, bx = np.where(mask)
        by_f = by.astype(np.float32)
        bx_f = bx.astype(np.float32)

        # Distancia mínima al borde más cercano (0 en el filo -> bw hacia el centro)
        d = np.minimum(
            np.minimum(by_f, (h - 1) - by_f),
            np.minimum(bx_f, (w - 1) - bx_f),
        )
        # Curva suave de transparencia: opaco-suave en el borde, se desvanece a 0 hacia el centro
        t = np.clip(1.0 - (d / bw), 0.0, 1.0)
        self._alpha_f = (t ** 2.3) * 0.82

        # Ángulo continuo alrededor del centro para flujo arcoíris sin costuras
        self._hue_base = (np.arctan2(by_f - h * 0.5, bx_f - w * 0.5) / (2.0 * np.pi)) % 1.0
        self._by = by
        self._bx = bx
        self._frame_bgra = np.zeros((h, w, 4), dtype=np.uint8)

        # Pre-renderizar la píldora superior con Pillow y alpha suave
        pw, ph = 350, 30
        pill = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        draw = ImageDraw.Draw(pill)
        draw.rounded_rectangle((1, 1, pw - 2, ph - 2), radius=14, fill=(13, 17, 23, 215), outline=(255, 255, 255, 130), width=1)
        font_path = Path(__file__).resolve().parent / "fonts" / "SpaceGrotesk.ttf"
        try:
            font = ImageFont.truetype(str(font_path), 12) if font_path.exists() else ImageFont.load_default()
        except Exception:
            font = ImageFont.load_default()
        text = "GHOST AI CONTROLANDO PC  •  [ESC] DETENER"
        draw.text((pw // 2, ph // 2), text, fill=(230, 237, 243, 240), font=font, anchor="mm")

        arr = np.array(pill, dtype=np.uint8)
        # Convertir RGBA -> BGRA pre-multiplicado
        a = arr[:, :, 3:4].astype(np.float32) / 255.0
        bgra = np.empty_like(arr)
        bgra[:, :, 0] = (arr[:, :, 2] * a[:, :, 0]).astype(np.uint8)
        bgra[:, :, 1] = (arr[:, :, 1] * a[:, :, 0]).astype(np.uint8)
        bgra[:, :, 2] = (arr[:, :, 0] * a[:, :, 0]).astype(np.uint8)
        bgra[:, :, 3] = arr[:, :, 3]
        self._pill_bgra = bgra
        x0 = (w - pw) // 2
        y0 = 12
        self._pill_pos = (x0, y0, pw, ph)

    def _init_gdi(self):
        if os.name != "nt" or self._hdc_mem is not None:
            return
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32

        self._hdc_screen = user32.GetDC(0)
        self._hdc_mem = gdi32.CreateCompatibleDC(self._hdc_screen)

        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = self._width
        bmi.biHeight = -self._height  # Top-down DIB
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0

        self._hbitmap = gdi32.CreateDIBSection(
            self._hdc_screen, ctypes.byref(bmi), 0, ctypes.byref(self._bits_ptr), None, 0
        )
        self._old_bitmap = gdi32.SelectObject(self._hdc_mem, self._hbitmap)

    def _ensure_window(self):
        if self._hwnd is not None:
            return

        self._width = self.master.winfo_screenwidth()
        self._height = self.master.winfo_screenheight()

        if os.name == "nt":
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            ex_style = (
                self.WS_EX_LAYERED
                | self.WS_EX_TRANSPARENT
                | self.WS_EX_TOPMOST
                | self.WS_EX_TOOLWINDOW
                | self.WS_EX_NOACTIVATE
            )
            hinst = kernel32.GetModuleHandleW(None)
            user32.CreateWindowExW.restype = ctypes.c_void_p
            hwnd = user32.CreateWindowExW(
                ex_style,
                "Static",
                "GhostGlowOverlay",
                self.WS_POPUP,
                0,
                0,
                self._width,
                self._height,
                None,
                None,
                hinst,
                None,
            )
            self._hwnd = hwnd

        self._prepare_buffers()
        self._init_gdi()

    def show(self):
        self._ensure_window()
        if self._active:
            return
        self._active = True
        self._render_frame()
        if os.name == "nt" and self._hwnd:
            user32 = ctypes.windll.user32
            user32.ShowWindow(self._hwnd, self.SW_SHOWNA)
            user32.SetWindowPos(
                self._hwnd,
                ctypes.c_void_p(self.HWND_TOPMOST),
                0, 0, 0, 0,
                self.SWP_NOMOVE | self.SWP_NOSIZE | self.SWP_NOACTIVATE,
            )
        self._schedule_next()

    def hide(self):
        self._active = False
        if self._anim_job:
            try:
                self.master.after_cancel(self._anim_job)
            except Exception:
                pass
            self._anim_job = None
        if os.name == "nt" and self._hwnd:
            ctypes.windll.user32.ShowWindow(self._hwnd, self.SW_HIDE)

    def _schedule_next(self):
        if self._active:
            self._anim_job = self.master.after(45, self._animate)

    def _animate(self):
        if not self._active:
            return
        self._render_frame()
        self._phase = (self._phase + 0.004) % 1.0
        self._schedule_next()

    def _render_frame(self):
        if os.name != "nt" or not self._hwnd or self._frame_bgra is None or not self._bits_ptr:
            return

        # Arcoíris pastel/neón suave (saturación moderada 0.72) moviéndose lento
        h = (self._hue_base + self._phase) % 1.0
        s = 0.72
        h6 = h * 6.0
        i = np.floor(h6).astype(np.int32) % 6
        f = h6 - np.floor(h6)
        p = 1.0 - s
        q = 1.0 - s * f
        t = 1.0 - s * (1.0 - f)

        r = np.empty_like(h)
        g = np.empty_like(h)
        b = np.empty_like(h)

        m0 = i == 0; m1 = i == 1; m2 = i == 2
        m3 = i == 3; m4 = i == 4; m5 = i == 5

        r[m0], g[m0], b[m0] = 1.0, t[m0], p
        r[m1], g[m1], b[m1] = q[m1], 1.0, p
        r[m2], g[m2], b[m2] = p, 1.0, t[m2]
        r[m3], g[m3], b[m3] = p, q[m3], 1.0
        r[m4], g[m4], b[m4] = t[m4], p, 1.0
        r[m5], g[m5], b[m5] = 1.0, p, q[m5]

        # Pre-multiplicar por el degradado de transparencia
        af = self._alpha_f
        by, bx = self._by, self._bx
        frame = self._frame_bgra
        frame[by, bx, 0] = (b * af * 255.0).astype(np.uint8)
        frame[by, bx, 1] = (g * af * 255.0).astype(np.uint8)
        frame[by, bx, 2] = (r * af * 255.0).astype(np.uint8)
        frame[by, bx, 3] = (af * 255.0).astype(np.uint8)

        # Pegar píldora superior
        if self._pill_bgra is not None:
            x0, y0, pw, ph = self._pill_pos
            frame[y0:y0 + ph, x0:x0 + pw] = self._pill_bgra

        ctypes.memmove(self._bits_ptr, frame.ctypes.data, frame.nbytes)

        pt_dst = ctypes.wintypes.POINT(0, 0)
        pt_src = ctypes.wintypes.POINT(0, 0)
        sz = ctypes.wintypes.SIZE(self._width, self._height)
        blend = _BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, alpha=255, AC_SRC_ALPHA=1

        ctypes.windll.user32.UpdateLayeredWindow(
            ctypes.c_void_p(self._hwnd), self._hdc_screen, ctypes.byref(pt_dst), ctypes.byref(sz),
            self._hdc_mem, ctypes.byref(pt_src), 0, ctypes.byref(blend), self.ULW_ALPHA
        )


# ==========================================
# 3. CONTROLADOR DE SESIÓN DE PC
# ==========================================

class PCControlSession:
    """
    Coordina los efectos visuales (bordes brillantes + cambio de cursor)
    y el estado de emergencia (stop/abort) entre el hilo de asyncio y Tkinter.
    """
    def __init__(self, tk_root: tk.Misc, on_state_change: Optional[Callable[[bool], None]] = None):
        self.tk_root = tk_root
        self.cursor_mgr = SystemCursorManager()
        self.overlay = ScreenGlowOverlay(tk_root)
        self.is_controlling = False
        self.abort_requested = False
        self.on_state_change = on_state_change
        self.last_screenshot_b64: Optional[str] = None

    def start_control(self):
        if self.abort_requested:
            return
        if not self.is_controlling:
            self.is_controlling = True
            self.cursor_mgr.activate()
            self.tk_root.after(0, self.overlay.show)
            if self.on_state_change:
                self.tk_root.after(0, lambda: self.on_state_change(True))

    def stop_control(self):
        if self.is_controlling:
            self.is_controlling = False
            self.cursor_mgr.restore()
            self.tk_root.after(0, self.overlay.hide)
            if self.on_state_change:
                self.tk_root.after(0, lambda: self.on_state_change(False))

    def emergency_abort(self):
        self.abort_requested = True
        self.stop_control()

    def reset_abort(self):
        self.abort_requested = False


# ==========================================
# 3.5 ESCRITURA DE TEXTO UNICODE (ACENTOS / EMOJIS)
# ==========================================

def _send_unicode_text(text: str) -> None:
    """Escribe texto Unicode carácter a carácter mediante SendInput (Windows)."""
    if os.name != "nt":
        pyautogui.write(text, interval=0.02)
        return

    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    INPUT_KEYBOARD = 1

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.wintypes.WORD),
            ("wScan", ctypes.wintypes.WORD),
            ("dwFlags", ctypes.wintypes.DWORD),
            ("time", ctypes.wintypes.DWORD),
            ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.wintypes.DWORD), ("union", _INPUTUNION)]

    user32 = ctypes.windll.user32

    def _send_units(units: List[int]):
        events = []
        for unit in units:
            for flags in (KEYEVENTF_UNICODE, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP):
                event = INPUT(type=INPUT_KEYBOARD)
                event.union.ki = KEYBDINPUT(0, unit, flags, 0, None)
                events.append(event)
        if not events:
            return
        array = (INPUT * len(events))(*events)
        user32.SendInput(len(events), array, ctypes.sizeof(INPUT))

    for line_index, line in enumerate(text.split("\n")):
        if line_index:
            pyautogui.press("enter")
        units: List[int] = []
        for ch in line:
            code = ord(ch)
            if code > 0xFFFF:  # Convertir a par suplente UTF-16
                code -= 0x10000
                units.extend([0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)])
            else:
                units.append(code)
        _send_units(units)


# ==========================================
# 4. HERRAMIENTAS DE CONTROL DE PC (AGENT)
# ==========================================

def build_screenshot_report(
    screen_size: tuple[int, int],
    preview_size: tuple[int, int],
    real_size: tuple[int, int],
    cursor: tuple[int, int],
    region_box: Optional[tuple[int, int, int, int]] = None,
) -> str:
    """Texto que recibe el modelo con la conversión exacta de coordenadas."""
    screen_w, screen_h = screen_size
    prev_w, prev_h = preview_size
    real_w, real_h = real_size
    pos_x, pos_y = cursor

    if region_box:
        base_w, base_h = region_box[2], region_box[3]
        origin_x, origin_y = region_box[0], region_box[1]
    else:
        base_w, base_h = screen_w, screen_h
        origin_x, origin_y = 0, 0

    factor_x = base_w / prev_w if prev_w else 1.0
    factor_y = base_h / prev_h if prev_h else 1.0

    parts = [
        "Captura de pantalla realizada.",
        f"Pantalla real (coordenadas del mouse): {screen_w}x{screen_h}.",
        f"Imagen enviada al modelo: {prev_w}x{prev_h}.",
        f"Resolución capturada: {real_w}x{real_h}.",
        f"Cursor actual: x={pos_x}, y={pos_y}.",
    ]
    if (
        abs(factor_x - 1.0) < 0.01
        and abs(factor_y - 1.0) < 0.01
        and origin_x == 0
        and origin_y == 0
    ):
        parts.append(
            "La imagen coincide con la pantalla: usa sus coordenadas tal cual."
        )
    else:
        parts.append(
            "Para pulsar un punto de la imagen, convierte a coordenadas de "
            f"pantalla: x_pantalla = x_imagen * {factor_x:.2f} + {origin_x}, "
            f"y_pantalla = y_imagen * {factor_y:.2f} + {origin_y}."
        )
    if region_box:
        parts.append(
            f"Región capturada desde left={origin_x}, top={origin_y} "
            f"({region_box[2]}x{region_box[3]})."
        )
    parts.append("La imagen fue adjuntada para que puedas verla.")
    return " ".join(parts)


def register_pc_tools(registry, pc_session: PCControlSession):
    """Registra herramientas de automatización de PC en un ToolRegistry existente."""

    def _check_abort() -> Optional[str]:
        if pc_session.abort_requested:
            return "CANCELADO: El usuario detuvo el control de la PC (ESC / Botón Detener)."
        return None

    async def _pc_screenshot(region: Optional[List[int]] = None, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()

        def _grab():
            img = None
            region_box = None
            try:
                with mss.mss() as sct:
                    monitor = sct.monitors[1]
                    if region and len(region) == 4:
                        # La región llega en coordenadas de mouse (pyautogui).
                        # mss captura en píxeles físicos: convertimos si el
                        # proceso está virtualizado por DPI.
                        region_box = tuple(map(int, region))
                        sw, sh = pyautogui.size()
                        scale_x = monitor["width"] / sw if sw else 1.0
                        scale_y = monitor["height"] / sh if sh else 1.0
                        mon = {
                            "left": int(round(region_box[0] * scale_x)),
                            "top": int(round(region_box[1] * scale_y)),
                            "width": max(1, int(round(region_box[2] * scale_x))),
                            "height": max(1, int(round(region_box[3] * scale_y))),
                        }
                    else:
                        mon = monitor
                    sct_img = sct.grab(mon)
                    img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
            except Exception:
                from PIL import ImageGrab
                bbox = None
                if region and len(region) == 4:
                    region_box = tuple(map(int, region))
                    try:
                        with mss.mss() as sct:
                            monitor = sct.monitors[1]
                        sw, sh = pyautogui.size()
                        scale_x = monitor["width"] / sw if sw else 1.0
                        scale_y = monitor["height"] / sh if sh else 1.0
                    except Exception:
                        scale_x = scale_y = 1.0
                    l, t, w_r, h_r = region_box
                    bbox = (
                        int(round(l * scale_x)),
                        int(round(t * scale_y)),
                        int(round((l + w_r) * scale_x)),
                        int(round((t + h_r) * scale_y)),
                    )
                img = ImageGrab.grab(bbox=bbox)

            real_size = img.size
            preview_size, b64 = encode_screenshot_jpeg(img)
            return real_size, preview_size, region_box, b64

        real_size, preview_size, region_box, b64 = await asyncio.to_thread(_grab)
        pc_session.last_screenshot_b64 = b64
        pos = pyautogui.position()
        screen_w, screen_h = pyautogui.size()
        return build_screenshot_report(
            screen_size=(screen_w, screen_h),
            preview_size=preview_size,
            real_size=real_size,
            cursor=(pos.x, pos.y),
            region_box=region_box,
        )

    async def _pc_mouse_move(x: int, y: int, duration: float = 0.25, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        await asyncio.to_thread(pyautogui.moveTo, int(x), int(y), duration=float(duration))
        return f"Cursor movido a ({int(x)}, {int(y)})."

    async def _pc_mouse_click(x: Optional[int] = None, y: Optional[int] = None, button: str = "left", clicks: int = 1, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        if x is not None and y is not None:
            await asyncio.to_thread(pyautogui.click, int(x), int(y), clicks=int(clicks), button=str(button))
            return f"Clic '{button}' (x{clicks}) realizado en ({int(x)}, {int(y)})."
        await asyncio.to_thread(pyautogui.click, clicks=int(clicks), button=str(button))
        pos = pyautogui.position()
        return f"Clic '{button}' (x{clicks}) realizado en posición actual ({pos.x}, {pos.y})."

    async def _pc_mouse_drag(x: int, y: int, duration: float = 0.4, button: str = "left", **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        await asyncio.to_thread(pyautogui.dragTo, int(x), int(y), duration=float(duration), button=str(button))
        return f"Mouse arrastrado hasta ({int(x)}, {int(y)})."

    async def _pc_mouse_scroll(clicks: int, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        await asyncio.to_thread(pyautogui.scroll, int(clicks))
        return f"Scroll de {int(clicks)} unidades realizado."

    async def _pc_keyboard_type(text: str, interval: float = 0.02, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        text = str(text)
        if os.name == "nt" and any(ord(ch) > 127 for ch in text):
            await asyncio.to_thread(_send_unicode_text, text)
            return f"Texto unicode escrito: {repr(text)}"
        await asyncio.to_thread(pyautogui.write, text, interval=float(interval))
        return f"Texto escrito: {repr(text)}"

    async def _pc_keyboard_press(key: str, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        await asyncio.to_thread(pyautogui.press, str(key))
        return f"Tecla '{key}' presionada."

    async def _pc_keyboard_hotkey(keys: List[str], **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()
        await asyncio.to_thread(pyautogui.hotkey, *[str(k) for k in keys])
        return f"Atajo ejecutado: {' + '.join(keys)}"

    async def _pc_window_list(**kwargs) -> str:
        def _list():
            if os.name == "nt":
                user32 = ctypes.windll.user32
                results = []
                WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                SMTO_ABORTIFHUNG = 0x0002
                WM_GETTEXT = 0x000D

                def _cb(hwnd, _lparam):
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    buf = ctypes.create_unicode_buffer(256)
                    res_len = ctypes.c_ulong(0)
                    ok = user32.SendMessageTimeoutW(
                        hwnd, WM_GETTEXT, 256, buf, SMTO_ABORTIFHUNG, 80, ctypes.byref(res_len)
                    )
                    title = buf.value.strip() if ok else ""
                    if title:
                        rect = ctypes.wintypes.RECT()
                        user32.GetWindowRect(hwnd, ctypes.byref(rect))
                        w = rect.right - rect.left
                        h = rect.bottom - rect.top
                        if w > 0 and h > 0:
                            is_active = (user32.GetForegroundWindow() == hwnd)
                            results.append(f"- '{title}' | pos=({rect.left}, {rect.top}) size=({w}x{h}) active={is_active}")
                    return True

                user32.EnumWindows(WNDENUMPROC(_cb), 0)
                return results[:30]

            wins = [w for w in gw.getAllWindows() if w.title.strip()]
            return [
                f"- '{w.title}' | pos=({w.left}, {w.top}) size=({w.width}x{w.height}) active={w.isActive}"
                for w in wins[:30]
            ]
        lines = await asyncio.to_thread(_list)
        return "\n".join(lines) if lines else "No se detectaron ventanas visibles."

    async def _pc_window_focus(title: str, **kwargs) -> str:
        err = _check_abort()
        if err:
            return err
        pc_session.start_control()

        def _focus():
            matches = gw.getWindowsWithTitle(title)
            if not matches:
                return f"No se encontró ninguna ventana con el título '{title}'."
            win = matches[0]
            try:
                if win.isMinimized:
                    win.restore()
                win.activate()
                return f"Ventana enfocada: '{win.title}'"
            except Exception as e:
                return f"No se pudo enfocar '{win.title}': {e}"

        return await asyncio.to_thread(_focus)

    registry.register_tool(
        name="pc_screenshot",
        description=(
            "Toma una captura de la pantalla actual de la PC y devuelve el tamaño "
            "real, el tamaño de la imagen enviada, el factor de conversión de "
            "coordenadas y la posición del cursor."
        ),
        parameters={
            "type": "object",
            "properties": {
                "region": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": (
                        "Opcional [left, top, width, height] en coordenadas de "
                        "pantalla/mouse para capturar solo una región."
                    ),
                }
            }
        },
        function=_pc_screenshot,
    )
    registry.register_tool(
        name="pc_mouse_move",
        description="Mueve el cursor del mouse a las coordenadas (x, y) de la pantalla.",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "duration": {"type": "number", "description": "Duración en segundos (default 0.25)"}
            },
            "required": ["x", "y"]
        },
        function=_pc_mouse_move,
    )
    registry.register_tool(
        name="pc_mouse_click",
        description="Hace clic con el mouse en las coordenadas (x, y) o en la posición actual.",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "middle"]},
                "clicks": {"type": "integer", "description": "1 para clic simple, 2 para doble clic"}
            }
        },
        function=_pc_mouse_click,
    )
    registry.register_tool(
        name="pc_mouse_drag",
        description="Arrastra el mouse desde la posición actual hasta (x, y).",
        parameters={
            "type": "object",
            "properties": {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "duration": {"type": "number"},
                "button": {"type": "string", "enum": ["left", "right"]}
            },
            "required": ["x", "y"]
        },
        function=_pc_mouse_drag,
    )
    registry.register_tool(
        name="pc_mouse_scroll",
        description="Hace scroll vertical (positivo hacia arriba, negativo hacia abajo).",
        parameters={
            "type": "object",
            "properties": {
                "clicks": {"type": "integer"}
            },
            "required": ["clicks"]
        },
        function=_pc_mouse_scroll,
    )
    registry.register_tool(
        name="pc_keyboard_type",
        description="Escribe texto con el teclado en la ventana activa.",
        parameters={
            "type": "object",
            "properties": {
                "text": {"type": "string"},
                "interval": {"type": "number"}
            },
            "required": ["text"]
        },
        function=_pc_keyboard_type,
    )
    registry.register_tool(
        name="pc_keyboard_press",
        description="Presiona una tecla especial o individual (ej. 'enter', 'tab', 'esc', 'win', 'backspace').",
        parameters={
            "type": "object",
            "properties": {
                "key": {"type": "string"}
            },
            "required": ["key"]
        },
        function=_pc_keyboard_press,
    )
    registry.register_tool(
        name="pc_keyboard_hotkey",
        description="Ejecuta una combinación de teclas (ej. ['ctrl', 'c'], ['alt', 'tab'], ['win', 'r']).",
        parameters={
            "type": "object",
            "properties": {
                "keys": {"type": "array", "items": {"type": "string"}}
            },
            "required": ["keys"]
        },
        function=_pc_keyboard_hotkey,
    )
    registry.register_tool(
        name="pc_window_list",
        description="Lista las ventanas abiertas actualmente en el escritorio con sus títulos y posiciones.",
        parameters={"type": "object", "properties": {}},
        function=_pc_window_list,
    )
    registry.register_tool(
        name="pc_window_focus",
        description="Enfoca y trae al frente una ventana cuyo título coincida parcialmente con 'title'.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string"}
            },
            "required": ["title"]
        },
        function=_pc_window_focus,
    )
