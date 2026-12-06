import asyncio
import ctypes
import json
import os
import queue
import random
import re
import threading
import time
import tkinter as tk
import uuid
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from typing import Any, Dict, List, Optional

import keyboard
from PIL import Image, ImageDraw, ImageTk

from main import ModelManager, ToolRegistry, ToolScopeManager
from notifications import Notifier
from pc_control import PCControlSession, register_pc_tools
from remote import RemoteHub
from voice import VoiceEngine

FONT_UI = "Space Grotesk"
FONT_MONO = "JetBrains Mono"

INPUT_PLACEHOLDER = "Ask anything, @ to mention, / for actions"
GEMINI_PLACEHOLDER = "Pregunta a Ghost"


def load_custom_fonts(root: tk.Tk):
    """Carga las fuentes propias de la app de forma privada sin usar fuentes del sistema."""
    fonts_dir = Path(__file__).resolve().parent / "fonts"
    if os.name == "nt":
        FR_PRIVATE = 0x10
        gdi32 = ctypes.windll.gdi32
        for fname in ("SpaceGrotesk.ttf", "JetBrainsMono.ttf"):
            fpath = fonts_dir / fname
            if fpath.exists():
                gdi32.AddFontResourceExW(str(fpath), FR_PRIVATE, 0)

    root.option_add("*Font", (FONT_UI, 10))
    try:
        style = ttk.Style(root)
        style.configure(".", font=(FONT_UI, 10))
    except Exception:
        pass


# ==========================================
# PALETA DE COLORES (TEMA GHOST NEÓN OSCURO)
# ==========================================
BG_MAIN = "#0B0F14"
BG_PANEL = "#11161D"
BG_INPUT = "#161D26"
BG_HOVER = "#1F2937"
BG_CODE = "#05080C"
FG_TEXT = "#E6EDF3"
FG_MUTED = "#8B949E"
FG_SUBTLE = "#484F58"
ACCENT_CYAN = "#00F5FF"
ACCENT_PURPLE = "#A855F7"
ACCENT_GREEN = "#2EA043"
ACCENT_RED = "#F85149"
ACCENT_YELLOW = "#D29922"
ACCENT_BLUE = "#388BFD"

# Superficies de la nueva interfaz (ChatGPT sidebar + Antigravity + Gemini)
BG_SIDEBAR_RAIL = "#070A0E"
BG_SIDEBAR = "#0D1117"
BG_SIDEBAR_ACTIVE = "#1C2430"
BG_COMPOSER = "#0D1813"
BORDER_COMPOSER = "#182C22"
FG_ANTIGRAVITY_GREEN = "#52B788"
BG_GEMINI = "#080C14"
BG_GEMINI_PILL = "#121824"
BORDER_GEMINI_PILL = "#1F293D"

HISTORY_DIR = Path.home() / ".ghost_app"
HISTORY_FILE = HISTORY_DIR / "chats.json"


class AsyncWorkerThread:
    """Ejecuta un event loop de asyncio en un hilo secundario sin bloquear Tkinter."""

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, coro) -> asyncio.Future:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def stop(self):
        try:
            self.loop.call_soon_threadsafe(self.loop.stop)
        except Exception:
            pass


class ModelConfigDialog(tk.Toplevel):
    """Ventana modal para configurar endpoints locales, API Keys y seleccionar modelo."""

    def __init__(self, parent: tk.Tk, model_manager: ModelManager, worker: AsyncWorkerThread, on_updated):
        super().__init__(parent)
        self.model_manager = model_manager
        self.worker = worker
        self.on_updated = on_updated

        self.title("Configurar Modelos y API Keys — Ghost App")
        self.geometry("580x520")
        self.configure(bg=BG_MAIN)
        self.transient(parent)
        self.grab_set()

        self._build_ui()
        self._refresh_models_list()

    def _build_ui(self):
        pad = {"padx": 16, "pady": 7}

        tk.Label(
            self, text="◈ GESTOR DE MODELOS Y ENDPOINTS",
            bg=BG_MAIN, fg=ACCENT_CYAN, font=(FONT_UI, 12, "bold")
        ).pack(anchor="w", padx=16, pady=(14, 6))

        # --- Sección Local ---
        local_frame = tk.LabelFrame(
            self, text=" Endpoint Local (Ollama / LM Studio / vLLM) ",
            bg=BG_PANEL, fg=FG_TEXT, font=(FONT_UI, 9, "bold"), bd=1, relief="groove"
        )
        local_frame.pack(fill="x", **pad)

        row_l = tk.Frame(local_frame, bg=BG_PANEL)
        row_l.pack(fill="x", padx=10, pady=8)

        tk.Label(row_l, text="URL:", bg=BG_PANEL, fg=FG_MUTED).pack(side="left")
        self.local_url_var = tk.StringVar(value="http://localhost:11434/v1")
        tk.Entry(
            row_l, textvariable=self.local_url_var, bg=BG_INPUT, fg=FG_TEXT,
            insertbackground=ACCENT_CYAN, relief="flat", width=36, font=(FONT_MONO, 9)
        ).pack(side="left", padx=8)

        tk.Button(
            row_l, text="Conectar Local", bg=ACCENT_CYAN, fg="#000000",
            font=(FONT_UI, 9, "bold"), relief="flat", padx=10, cursor="hand2",
            command=self._connect_local
        ).pack(side="right")

        # --- Sección API ---
        api_frame = tk.LabelFrame(
            self, text=" Proveedor API en la Nube ",
            bg=BG_PANEL, fg=FG_TEXT, font=(FONT_UI, 9, "bold"), bd=1, relief="groove"
        )
        api_frame.pack(fill="x", **pad)

        grid_a = tk.Frame(api_frame, bg=BG_PANEL)
        grid_a.pack(fill="x", padx=10, pady=8)

        tk.Label(grid_a, text="Proveedor:", bg=BG_PANEL, fg=FG_MUTED).grid(row=0, column=0, sticky="w", pady=3)
        self.provider_var = tk.StringVar(value="openrouter")
        ttk.Combobox(
            grid_a, textvariable=self.provider_var,
            values=["openrouter", "google", "openai", "deepseek", "unorouter"],
            state="readonly", width=18
        ).grid(row=0, column=1, sticky="w", padx=8, pady=3)

        tk.Label(grid_a, text="API Key:", bg=BG_PANEL, fg=FG_MUTED).grid(row=1, column=0, sticky="w", pady=3)
        self.api_key_var = tk.StringVar()
        tk.Entry(
            grid_a, textvariable=self.api_key_var, show="*", bg=BG_INPUT, fg=FG_TEXT,
            insertbackground=ACCENT_CYAN, relief="flat", width=36, font=(FONT_MONO, 9)
        ).grid(row=1, column=1, sticky="w", padx=8, pady=3)

        tk.Button(
            grid_a, text="Verificar y Agregar", bg=ACCENT_PURPLE, fg="#FFFFFF",
            font=(FONT_UI, 9, "bold"), relief="flat", padx=10, cursor="hand2",
            command=self._connect_api
        ).grid(row=1, column=2, padx=6, pady=3)

        # --- Selector de Modelo ---
        sel_frame = tk.LabelFrame(
            self, text=" Seleccionar Modelo Activo ",
            bg=BG_PANEL, fg=FG_TEXT, font=(FONT_UI, 9, "bold"), bd=1, relief="groove"
        )
        sel_frame.pack(fill="both", expand=True, **pad)

        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._refresh_models_list())
        search_row = tk.Frame(sel_frame, bg=BG_PANEL)
        search_row.pack(fill="x", padx=10, pady=(8, 4))
        tk.Label(search_row, text="Filtrar:", bg=BG_PANEL, fg=FG_MUTED).pack(side="left")
        tk.Entry(
            search_row, textvariable=self.search_var, bg=BG_INPUT, fg=FG_TEXT,
            insertbackground=ACCENT_CYAN, relief="flat", font=(FONT_UI, 9)
        ).pack(side="left", fill="x", expand=True, padx=8)

        self.models_listbox = tk.Listbox(
            sel_frame, bg=BG_INPUT, fg=FG_TEXT, selectbackground=ACCENT_PURPLE,
            selectforeground="#FFFFFF", relief="flat", font=(FONT_MONO, 9),
            activestyle="none"
        )
        self.models_listbox.pack(fill="both", expand=True, padx=10, pady=4)
        self.models_listbox.bind("<Double-Button-1>", lambda *_: self._apply_selected_model())

        btn_row = tk.Frame(self, bg=BG_MAIN)
        btn_row.pack(fill="x", padx=16, pady=(4, 14))

        self.status_lbl = tk.Label(btn_row, text="", bg=BG_MAIN, fg=ACCENT_YELLOW, font=(FONT_UI, 9))
        self.status_lbl.pack(side="left")

        tk.Button(
            btn_row, text="Usar Modelo Seleccionado", bg=ACCENT_GREEN, fg="#FFFFFF",
            font=(FONT_UI, 9, "bold"), relief="flat", padx=12, pady=5, cursor="hand2",
            command=self._apply_selected_model
        ).pack(side="right")

        self._model_mapping: Dict[int, tuple] = {}

    def _connect_local(self):
        url = self.local_url_var.get().strip()
        if not url:
            return
        self.status_lbl.config(text="Conectando a endpoint local...", fg=ACCENT_CYAN)

        async def _task():
            ok = await self.model_manager.add_local_endpoint("Local", url)
            self.after(0, lambda: self._on_endpoint_result(ok, "Local conectado" if ok else "Error al conectar local"))

        self.worker.submit(_task())

    def _connect_api(self):
        prov = self.provider_var.get().strip()
        key = self.api_key_var.get().strip()
        if not key:
            messagebox.showwarning("API Key vacía", "Ingresa una API Key válida.", parent=self)
            return
        self.status_lbl.config(text=f"Verificando {prov}...", fg=ACCENT_CYAN)

        async def _task():
            ok = await self.model_manager.add_api_endpoint(prov, key)
            self.after(0, lambda: self._on_endpoint_result(ok, f"{prov} agregado" if ok else f"Error con {prov}"))

        self.worker.submit(_task())

    def _on_endpoint_result(self, ok: bool, msg: str):
        self.status_lbl.config(text=msg, fg=ACCENT_GREEN if ok else ACCENT_RED)
        self._refresh_models_list()
        self.on_updated()

    def _refresh_models_list(self):
        self.models_listbox.delete(0, tk.END)
        self._model_mapping.clear()
        flt = self.search_var.get().strip().lower()
        idx = 0

        for ep_name, ep in self.model_manager.endpoints.items():
            free_models = self.model_manager._get_free_models(ep)
            if free_models and (not flt or "random" in flt or "free" in flt):
                label = f"✦ [RANDOM FREE] {ep_name} ({len(free_models)} modelos)"
                self.models_listbox.insert(tk.END, label)
                self._model_mapping[idx] = (ep, "random_free")
                idx += 1

            for m in ep.available_models:
                if flt and flt not in m.lower() and flt not in ep_name.lower():
                    continue
                label = f"[{ep.provider_type.upper()}] {ep_name} -> {m}"
                self.models_listbox.insert(tk.END, label)
                self._model_mapping[idx] = (ep, m)
                idx += 1

    def _apply_selected_model(self):
        sel = self.models_listbox.curselection()
        if not sel:
            return
        ep, model_name = self._model_mapping[sel[0]]
        self.model_manager.active_endpoint = ep
        if model_name == "random_free":
            self.model_manager.is_random_free_mode = True
            self.model_manager.active_model = random.choice(self.model_manager._get_free_models(ep))
        else:
            self.model_manager.is_random_free_mode = False
            self.model_manager.active_model = model_name
        self.model_manager.save_config()
        self.on_updated()
        self.destroy()


class GhostDesktopApp:
    """Aplicación de escritorio Ghost App con control visual y autónomo de la PC."""

    MAX_CONTEXT_MESSAGES = 80
    MAX_AGENT_TURNS = 24

    def __init__(self, root: tk.Tk):
        self.root = root
        load_custom_fonts(self.root)
        self.root.title("◈ Ghost App — AI PC Controller")
        self.root.geometry("1180x780")
        self.root.minsize(1000, 640)
        self.root.configure(bg=BG_MAIN)
        self._set_window_icon()
        self._style_ttk()

        self.worker = AsyncWorkerThread()
        self.model_manager = ModelManager()
        self.scope = ToolScopeManager(mode="project", project_root=os.getcwd())

        # En modo App iniciamos con review_policy="auto" para que el control de PC sea fluido;
        # el usuario siempre puede cambiarlo a "ask" o abortar con ESC.
        self.registry = ToolRegistry(
            scope_manager=self.scope,
            review_policy="auto",
            model_manager=self.model_manager,
        )

        self.pc_session = PCControlSession(self.root, on_state_change=self._on_pc_control_state)
        register_pc_tools(self.registry, self.pc_session)

        self._busy = False
        self._thinking_job: Optional[str] = None
        self._thinking_phase = 0
        self._placeholder_active = False

        # Modo desktop
        self.pc_tools_enabled = True
        self.auto_verify_enabled = True

        # Streaming, voz y notificaciones
        self._ui_queue: "queue.Queue[tuple]" = queue.Queue()
        self._ui_polling = False
        self._agent_future = None
        self._stream_started = False
        self._stream_start_index: Optional[str] = None
        self._stream_buffer: List[str] = []
        self._last_assistant_text = ""
        self.voice = VoiceEngine()
        self.voice_enabled = False
        self.notifier = Notifier()
        self.notifications_enabled = True
        self._toast: Optional[tk.Toplevel] = None

        # Control remoto desde el celular (servidor local + QR)
        self.remote = RemoteHub()
        self.remote.state_provider = self._remote_state
        self.remote_active = False
        self._remote_dialog: Optional[tk.Toplevel] = None
        self._remote_clients_label: Optional[tk.Label] = None
        self._remote_qr_photo = None
        self._confirm_dialog: Optional[tk.Toplevel] = None
        self._confirm_future = None

        # Historial de conversaciones (sidebar estilo ChatGPT)
        self._chats: List[Dict[str, Any]] = []
        self._active_chat_id: Optional[str] = None
        self._empty = True
        self._load_history()

        self._init_messages()
        self._build_menu()
        self._build_ui()
        self._bind_shortcuts()
        self._update_model_label()
        self._start_ui_poller()
        self._poll_processes()
        self._poll_remote()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------
    # ICONO Y MENÚ
    # ------------------------------------------

    def _set_window_icon(self):
        """Genera un icono de fantasma neón para la ventana y la barra de tareas."""
        try:
            size = 64
            img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((2, 2, size - 2, size - 2), radius=16, fill=(13, 17, 23, 255), outline=(0, 245, 255, 255), width=2)
            d.rounded_rectangle((17, 15, 47, 42), radius=13, fill=(0, 245, 255, 255))
            d.polygon(
                [(17, 42), (47, 42), (47, 52), (42, 47), (37, 53), (32, 47), (27, 53), (22, 47), (17, 51)],
                fill=(0, 245, 255, 255),
            )
            d.ellipse((24, 25, 31, 34), fill=(13, 17, 23, 255))
            d.ellipse((34, 25, 41, 34), fill=(13, 17, 23, 255))
            self._icon_photo = ImageTk.PhotoImage(img)
            self.root.iconphoto(True, self._icon_photo)
        except Exception:
            self._icon_photo = None

    def _style_ttk(self):
        """Adapta los widgets ttk (Combobox, etc.) al tema oscuro."""
        try:
            style = ttk.Style(self.root)
            style.theme_use("clam")
            style.configure(
                "TCombobox",
                fieldbackground=BG_INPUT, background=BG_INPUT, foreground=FG_TEXT,
                arrowcolor=ACCENT_CYAN, bordercolor=BG_HOVER,
                lightcolor=BG_INPUT, darkcolor=BG_INPUT,
                selectbackground=BG_INPUT, selectforeground=FG_TEXT,
            )
            style.map(
                "TCombobox",
                fieldbackground=[("readonly", BG_INPUT)],
                foreground=[("readonly", FG_TEXT)],
                background=[("readonly", BG_INPUT)],
            )
            self.root.option_add("*TCombobox*Listbox.background", BG_INPUT)
            self.root.option_add("*TCombobox*Listbox.foreground", FG_TEXT)
            self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_PURPLE)
            self.root.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        except Exception:
            pass

    def _build_menu(self):
        menu_kwargs = dict(
            bg=BG_PANEL, fg=FG_TEXT, activebackground=ACCENT_PURPLE,
            activeforeground="#FFFFFF", bd=0,
        )
        menubar = tk.Menu(self.root, **menu_kwargs)
        self.root.config(menu=menubar)

        session_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        session_menu.add_command(label="Nueva conversación", accelerator="Ctrl+N", command=self._new_conversation)
        session_menu.add_command(label="Limpiar pantalla", accelerator="Ctrl+L", command=self._clear_screen)
        session_menu.add_separator()
        session_menu.add_command(label="Salir", accelerator="Ctrl+Q", command=self._on_close)
        menubar.add_cascade(label="Sesión", menu=session_menu)

        model_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        model_menu.add_command(label="Configurar modelos y API Keys…", command=self._open_models_dialog)
        menubar.add_cascade(label="Modelo", menu=model_menu)

        mode_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        self._menu_policy_var = tk.BooleanVar(value=True)
        self._menu_pc_var = tk.BooleanVar(value=True)
        self._menu_verify_var = tk.BooleanVar(value=True)
        mode_menu.add_checkbutton(
            label="Modo autónomo (sin confirmaciones)",
            variable=self._menu_policy_var,
            command=lambda: self._set_policy(self._menu_policy_var.get()),
        )
        mode_menu.add_checkbutton(
            label="Herramientas de control de PC",
            variable=self._menu_pc_var,
            command=lambda: self._set_pc_tools(self._menu_pc_var.get()),
        )
        mode_menu.add_checkbutton(
            label="Verificación visual automática",
            variable=self._menu_verify_var,
            command=lambda: self._set_auto_verify(self._menu_verify_var.get()),
        )
        mode_menu.add_separator()
        mode_menu.add_command(label="Detener control de PC (ESC)", command=self._emergency_stop)
        menubar.add_cascade(label="Modo", menu=mode_menu)

        audio_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        self._menu_voice_var = tk.BooleanVar(value=False)
        self._menu_notify_var = tk.BooleanVar(value=True)
        audio_menu.add_checkbutton(
            label="Leer respuestas en voz alta",
            variable=self._menu_voice_var,
            command=lambda: self._set_voice(self._menu_voice_var.get()),
        )
        audio_menu.add_command(label="Detener voz", command=self.voice.stop)
        audio_menu.add_command(label="Probar voz", command=self._test_voice)
        audio_menu.add_separator()
        audio_menu.add_checkbutton(
            label="Notificaciones de escritorio",
            variable=self._menu_notify_var,
            command=lambda: self._set_notifications(self._menu_notify_var.get()),
        )
        audio_menu.add_command(label="Probar notificación", command=self._test_notification)
        menubar.add_cascade(label="Voz", menu=audio_menu)

        remote_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        self._menu_remote_var = tk.BooleanVar(value=False)
        remote_menu.add_checkbutton(
            label="Control desde el celular",
            variable=self._menu_remote_var,
            command=self._toggle_remote,
        )
        remote_menu.add_command(label="Mostrar QR de conexión", command=self._show_remote_qr)
        remote_menu.add_command(label="Copiar enlace remoto", command=self._copy_remote_url)
        menubar.add_cascade(label="Remoto", menu=remote_menu)

        help_menu = tk.Menu(menubar, tearoff=0, **menu_kwargs)
        help_menu.add_command(label="Atajos de teclado", command=self._show_shortcuts)
        help_menu.add_command(label="Acerca de Ghost App", command=self._show_about)
        menubar.add_cascade(label="Ayuda", menu=help_menu)

    # ------------------------------------------
    # CONSTRUCCIÓN DE LA INTERFAZ
    # ------------------------------------------

    def _button(self, parent, text, command, bg, fg, hover, pad=(10, 4), small=False):
        btn = tk.Button(
            parent, text=text, command=command, bg=bg, fg=fg,
            font=(FONT_UI, 8 if small else 9, "bold"), relief="flat",
            padx=pad[0], pady=pad[1], cursor="hand2", bd=0,
            activebackground=hover, activeforeground=fg,
        )
        btn.bind("<Enter>", lambda _e, b=btn, c=hover: b.config(bg=c))
        btn.bind("<Leave>", lambda _e, b=btn, c=bg: b.config(bg=c))
        return btn

    def _build_ui(self):
        # --- Contenedor principal: sidebar + área de trabajo ---
        shell = tk.Frame(self.root, bg=BG_MAIN)
        shell.pack(fill="both", expand=True)

        self._build_sidebar(shell)

        main = tk.Frame(shell, bg=BG_MAIN)
        main.pack(side="left", fill="both", expand=True)

        self._build_topbar(main)

        # --- Barra de estado (inferior) ---
        status_bar = tk.Frame(main, bg=BG_PANEL, height=28)
        status_bar.pack(fill="x", side="bottom")
        status_bar.pack_propagate(False)

        self.pc_badge = tk.Label(
            status_bar, text="● PC INACTIVO", bg=BG_INPUT, fg=FG_MUTED,
            font=(FONT_UI, 8, "bold"), padx=8, pady=2
        )
        self.pc_badge.pack(side="left", padx=(16, 4), pady=4)

        self.status_left = tk.Label(
            status_bar, text="Listo", bg=BG_PANEL, fg=FG_MUTED,
            font=(FONT_UI, 8)
        )
        self.status_left.pack(side="left", padx=(6, 4))

        tk.Label(
            status_bar, text="Ctrl+N nueva · Ctrl+R remoto · Enter enviar · Esc detener",
            bg=BG_PANEL, fg=FG_MUTED, font=(FONT_UI, 8)
        ).pack(side="right", padx=16)

        # --- Compositor (abajo, estilo Antigravity) ---
        self._build_composer(main)

        # --- Área de chat / pantalla de inicio (estilo Gemini) ---
        chat_area = tk.Frame(main, bg=BG_MAIN)
        chat_area.pack(fill="both", expand=True, padx=18, pady=(8, 0))
        self.chat_area = chat_area

        self.chat_box = scrolledtext.ScrolledText(
            chat_area, bg=BG_MAIN, fg=FG_TEXT, font=(FONT_UI, 10),
            wrap="word", relief="flat", padx=14, pady=12, state="disabled",
            insertbackground=ACCENT_CYAN, spacing1=1, spacing3=1
        )

        self.chat_box.tag_config("user_name", foreground=ACCENT_PURPLE, font=(FONT_UI, 10, "bold"))
        self.chat_box.tag_config("assistant_name", foreground=ACCENT_CYAN, font=(FONT_UI, 10, "bold"))
        self.chat_box.tag_config("tool", foreground=ACCENT_YELLOW, font=(FONT_MONO, 9))
        self.chat_box.tag_config("toolresult", foreground=FG_MUTED, font=(FONT_MONO, 9))
        self.chat_box.tag_config("system", foreground=FG_MUTED, font=(FONT_UI, 9, "italic"))
        self.chat_box.tag_config("error", foreground=ACCENT_RED, font=(FONT_UI, 9, "bold"))
        self.chat_box.tag_config("error_detail", foreground="#FF9B94", font=(FONT_UI, 9))
        self.chat_box.tag_config("error_hint", foreground=FG_MUTED, font=(FONT_UI, 9, "italic"))
        self.chat_box.tag_config("success", foreground=ACCENT_GREEN, font=(FONT_UI, 9, "bold"))
        self.chat_box.tag_config("body", foreground=FG_TEXT, font=(FONT_UI, 10), spacing1=2, spacing3=2)
        self.chat_box.tag_config("bold", foreground=FG_TEXT, font=(FONT_UI, 10, "bold"))
        self.chat_box.tag_config("italic", foreground=FG_MUTED, font=(FONT_UI, 10, "italic"))
        self.chat_box.tag_config(
            "inlinecode", foreground=ACCENT_YELLOW, background=BG_INPUT, font=(FONT_MONO, 9)
        )
        self.chat_box.tag_config(
            "codeblock", foreground=FG_TEXT, background=BG_CODE, font=(FONT_MONO, 9),
            lmargin1=12, lmargin2=12, spacing1=4, spacing3=4
        )
        self.chat_box.tag_config("bullet", foreground=FG_TEXT, font=(FONT_UI, 10))

        self.start_frame = tk.Frame(chat_area, bg=BG_MAIN)
        self._build_start_screen(self.start_frame)

        self._build_chat_context_menu()
        self._update_empty_state()
        self._refresh_history()
        self._show_placeholder()

    # ------------------------------------------
    # SIDEBAR, TOP BAR Y COMPOSITOR
    # ------------------------------------------

    def _build_sidebar(self, parent):
        # Contenedor general del sidebar (Rail de iconos + Panel de navegación)
        sidebar = tk.Frame(parent, bg=BG_SIDEBAR, width=284)
        sidebar.pack(side="left", fill="y")
        sidebar.pack_propagate(False)

        # ----------------------------------------------------
        # 1. Rail de iconos izquierdo (ultra-fino, estilo Codex / ChatGPT)
        # ----------------------------------------------------
        rail = tk.Frame(sidebar, bg=BG_SIDEBAR_RAIL, width=48)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)

        # Icono Casa (Home) activo arriba
        home_pill = tk.Frame(rail, bg="#1E293B", padx=6, pady=6)
        home_pill.pack(pady=(14, 10))
        home_lbl = tk.Label(
            home_pill, text="⌂", bg="#1E293B", fg=FG_TEXT,
            font=(FONT_UI, 13, "bold"), cursor="hand2"
        )
        home_lbl.pack()
        home_lbl.bind("<Button-1>", lambda _e: self._new_conversation())

        # Iconos de navegación del rail
        rail_icons = [
            ("◎", "Galería / Capturas", self._on_rail_gallery),
            ("≡", "Procesos y Tareas", self._on_rail_tasks),
            ("◇", "Documentación / Atajos", self._show_shortcuts),
            ("●", "Historial de sesiones", self._show_search_box),
            ("•••", "Más opciones", self._show_plus_menu),
            ("⇄", "Conectar celular (QR)", self._show_remote_qr),
        ]
        for icon, tip, cmd in rail_icons:
            btn = tk.Label(
                rail, text=icon, bg=BG_SIDEBAR_RAIL, fg=FG_MUTED,
                font=(FONT_UI, 11), cursor="hand2", pady=8
            )
            btn.pack(fill="x")
            btn.bind("<Button-1>", lambda _e, c=cmd: c())
            btn.bind("<Enter>", lambda _e, b=btn: b.config(fg=FG_TEXT))
            btn.bind("<Leave>", lambda _e, b=btn: b.config(fg=FG_MUTED))

        # Avatar inferior estilo Codex (círculo esmeralda con iniciales "GH")
        avatar_frame = tk.Frame(rail, bg=BG_SIDEBAR_RAIL)
        avatar_frame.pack(side="bottom", pady=(0, 16))
        avatar = tk.Label(
            avatar_frame, text="GH", bg="#10A37F", fg="#FFFFFF",
            font=(FONT_UI, 9, "bold"), padx=6, pady=4, cursor="hand2"
        )
        avatar.pack()
        avatar.bind("<Button-1>", lambda _e: self._open_models_dialog())

        # ----------------------------------------------------
        # 2. Panel principal del sidebar (Lista de chats, proyectos)
        # ----------------------------------------------------
        nav = tk.Frame(sidebar, bg=BG_SIDEBAR)
        nav.pack(side="left", fill="both", expand=True)

        # Header: Codex ▾ + Campana + Lupa
        header = tk.Frame(nav, bg=BG_SIDEBAR)
        header.pack(fill="x", padx=12, pady=(14, 8))

        brand_btn = tk.Label(
            header, text="Ghost ▾", bg=BG_SIDEBAR, fg=FG_TEXT,
            font=(FONT_UI, 11, "bold"), cursor="hand2"
        )
        brand_btn.pack(side="left")
        brand_btn.bind("<Button-1>", lambda _e: self._show_brand_menu(brand_btn))

        # Iconos derecha: Lupa y Campana
        bell_btn = tk.Label(
            header, text="◉", bg=BG_SIDEBAR, fg=FG_MUTED,
            font=(FONT_UI, 10), cursor="hand2", padx=4
        )
        bell_btn.pack(side="right")
        bell_btn.bind("<Button-1>", lambda _e: self._test_notification())
        bell_btn.bind("<Enter>", lambda _e: bell_btn.config(fg=FG_TEXT))
        bell_btn.bind("<Leave>", lambda _e: bell_btn.config(fg=FG_MUTED))

        search_toggle_btn = tk.Label(
            header, text="✦", bg=BG_SIDEBAR, fg=FG_MUTED,
            font=(FONT_UI, 10), cursor="hand2", padx=4
        )
        search_toggle_btn.pack(side="right")
        search_toggle_btn.bind("<Button-1>", lambda _e: self._toggle_search_box())
        search_toggle_btn.bind("<Enter>", lambda _e: search_toggle_btn.config(fg=FG_TEXT))
        search_toggle_btn.bind("<Leave>", lambda _e: search_toggle_btn.config(fg=FG_MUTED))

        # Botón "Chat nuevo" con icono de pluma/lápiz (estilo ChatGPT)
        new_chat_btn = tk.Frame(
            nav, bg="#161B22", cursor="hand2",
            highlightbackground="#21262D", highlightthickness=1
        )
        new_chat_btn.pack(fill="x", padx=12, pady=(4, 8))
        new_chat_lbl = tk.Label(
            new_chat_btn, text="+   Chat nuevo", bg="#161B22", fg=FG_TEXT,
            font=(FONT_UI, 9, "bold"), padx=10, pady=7, cursor="hand2", anchor="w"
        )
        new_chat_lbl.pack(fill="x")
        for w in (new_chat_btn, new_chat_lbl):
            w.bind("<Button-1>", lambda _e: self._new_conversation())
            w.bind("<Enter>", lambda _e: [new_chat_btn.config(bg="#21262D"), new_chat_lbl.config(bg="#21262D")])
            w.bind("<Leave>", lambda _e: [new_chat_btn.config(bg="#161B22"), new_chat_lbl.config(bg="#161B22")])

        # Barra de búsqueda (oculta por defecto; se abre con la lupa)
        self.search_container = tk.Frame(nav, bg=BG_SIDEBAR)
        self.history_search = tk.Entry(
            self.search_container, bg=BG_INPUT, fg=FG_TEXT, insertbackground=ACCENT_CYAN,
            relief="flat", font=(FONT_UI, 9), highlightthickness=1,
            highlightbackground=BG_HOVER
        )
        self.history_search.pack(fill="x", ipady=4)
        self.history_search.bind("<KeyRelease>", lambda _e: self._refresh_history())
        self._search_placeholder_active = False
        self._show_search_placeholder()
        self.history_search.bind("<FocusIn>", lambda _e: self._hide_search_placeholder())
        self.history_search.bind("<FocusOut>", lambda _e: self._show_search_placeholder())

        # Sección PROYECTOS (estilo ChatGPT / Codex)
        self._projects_header = tk.Label(
            nav, text="Proyectos", bg=BG_SIDEBAR, fg=FG_MUTED,
            font=(FONT_UI, 8, "bold")
        )
        self._projects_header.pack(anchor="w", padx=14, pady=(8, 2))

        project_name = Path(self.scope.project_root).name or "No hay proyectos"
        self.sidebar_project_btn = tk.Label(
            nav, text=f"◆  {project_name}" if self.scope.mode == "project" else "No hay proyectos",
            bg=BG_SIDEBAR, fg=FG_MUTED, font=(FONT_UI, 8),
            cursor="hand2", anchor="w", padx=14, pady=3
        )
        self.sidebar_project_btn.pack(fill="x")
        self.sidebar_project_btn.bind("<Button-1>", lambda _e: self._choose_project())
        self.sidebar_project_btn.bind("<Enter>", lambda _e: self.sidebar_project_btn.config(fg=FG_TEXT))
        self.sidebar_project_btn.bind("<Leave>", lambda _e: self.sidebar_project_btn.config(fg=FG_MUTED))

        # Sección RECIENTES (estilo ChatGPT / Codex)
        tk.Label(
            nav, text="Recientes", bg=BG_SIDEBAR, fg=FG_MUTED,
            font=(FONT_UI, 8, "bold")
        ).pack(anchor="w", padx=14, pady=(12, 4))

        list_wrap = tk.Frame(nav, bg=BG_SIDEBAR)
        list_wrap.pack(fill="both", expand=True)
        self._history_canvas, self._history_list = self._make_scrollable(list_wrap)

        # Pie inferior del nav (enlace a ajustes / remoto rápido)
        bottom_nav = tk.Frame(nav, bg=BG_SIDEBAR)
        bottom_nav.pack(fill="x", side="bottom", padx=10, pady=8)
        tk.Frame(bottom_nav, bg="#161B22", height=1).pack(fill="x", pady=(0, 6))

        remoto_status_text = "⇄ Celular vinculado" if self.remote.running else "⇄ Celular desconectado"
        self.sidebar_remote_status = tk.Label(
            bottom_nav, text=remoto_status_text, bg=BG_SIDEBAR,
            fg=ACCENT_GREEN if self.remote.running else FG_MUTED,
            font=(FONT_UI, 8), anchor="w", cursor="hand2"
        )
        self.sidebar_remote_status.pack(fill="x", padx=4, pady=2)
        self.sidebar_remote_status.bind("<Button-1>", lambda _e: self._toggle_remote())

    def _show_brand_menu(self, widget):
        menu = tk.Menu(
            self.root, tearoff=0, bg=BG_PANEL, fg=FG_TEXT,
            activebackground=ACCENT_PURPLE, activeforeground="#FFFFFF", bd=0,
        )
        menu.add_command(label="Nuevo chat", command=self._new_conversation)
        menu.add_command(label="Configurar modelos…", command=self._open_models_dialog)
        menu.add_command(label="Control remoto (QR)", command=self._show_remote_qr)
        menu.add_separator()
        menu.add_command(label="Acerca de Ghost", command=self._show_about)
        try:
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() + widget.winfo_height() + 4
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _show_search_box(self):
        if not self.search_container.winfo_ismapped():
            self.search_container.pack(
                fill="x", padx=12, pady=(0, 6),
                before=self._projects_header,
            )
        self.history_search.focus_set()

    def _show_search_placeholder(self):
        if self._search_placeholder_active:
            return
        if not self.history_search.get().strip():
            self._search_placeholder_active = True
            self.history_search.insert(0, "Buscar chats…")
            self.history_search.config(fg=FG_MUTED)

    def _hide_search_placeholder(self):
        if self._search_placeholder_active:
            self._search_placeholder_active = False
            self.history_search.delete(0, tk.END)
            self.history_search.config(fg=FG_TEXT)

    def _toggle_search_box(self):
        if self.search_container.winfo_ismapped():
            self.search_container.pack_forget()
        else:
            self._show_search_box()

    def _on_rail_gallery(self):
        # Toma una captura instantánea y la muestra
        self._set_status("Tomando captura de pantalla…", ACCENT_CYAN)
        self.worker.submit(self._take_quick_snapshot())

    async def _take_quick_snapshot(self):
        try:
            res = await self.registry.execute_tool("pc_screenshot", {})
            self._ui(self._set_status, "◎ Captura guardada para el modelo.", ACCENT_GREEN)
        except Exception as e:
            self._ui(self._set_status, f"Error en captura: {e}", ACCENT_RED)

    def _on_rail_tasks(self):
        active = self.registry.proc_manager.get_active_processes()
        msg = f"Procesos activos en segundo plano: {len(active)}"
        if active:
            msg += "\n" + "\n".join(f"• [{p['id']}] {p['command']}" for p in active[:5])
        messagebox.showinfo("Procesos y Tareas", msg, parent=self.root)

    def _make_scrollable(self, parent):
        canvas = tk.Canvas(parent, bg=BG_SIDEBAR, highlightthickness=0, bd=0)
        scroll = tk.Scrollbar(
            parent, orient="vertical", command=canvas.yview,
            bg=BG_SIDEBAR, troughcolor=BG_SIDEBAR, bd=0,
            activebackground=BG_HOVER, relief="flat",
        )
        inner = tk.Frame(canvas, bg=BG_SIDEBAR)
        window = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.bind(
            "<Configure>",
            lambda e: canvas.itemconfigure(window, width=e.width),
        )
        canvas.configure(yscrollcommand=scroll.set)

        def _wheel(event):
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

        canvas.bind("<MouseWheel>", _wheel)
        inner.bind("<MouseWheel>", _wheel)

        canvas.pack(side="left", fill="both", expand=True, padx=(10, 0))
        scroll.pack(side="right", fill="y")
        return canvas, inner

    def _scroll_history(self, event):
        try:
            self._history_canvas.yview_scroll(
                -1 if event.delta > 0 else 1, "units"
            )
        except Exception:
            pass

    def _build_topbar(self, parent):
        top = tk.Frame(parent, bg=BG_MAIN, height=64)
        top.pack(fill="x", side="top")
        top.pack_propagate(False)

        left = tk.Frame(top, bg=BG_MAIN)
        left.pack(side="left", padx=(20, 0), pady=8)
        tk.Label(
            left, text="Chat", bg=BG_MAIN, fg=FG_MUTED,
            font=(FONT_UI, 8, "bold")
        ).pack(anchor="w")
        self.chat_title_label = tk.Label(
            left, text="Nuevo chat", bg=BG_MAIN, fg=FG_TEXT,
            font=(FONT_UI, 11, "bold")
        )
        self.chat_title_label.pack(anchor="w")

        self.stop_btn = self._button(
            top, "■ Detener", self._emergency_stop,
            ACCENT_RED, "#FFFFFF", "#FF7B72", pad=(12, 5)
        )
        self.stop_btn.pack(side="right", padx=(4, 20))

        self._button(
            top, "◈ Modelos", self._open_models_dialog,
            BG_INPUT, FG_TEXT, BG_HOVER, pad=(10, 5)
        ).pack(side="right", padx=4)

        self.policy_btn = self._button(
            top, "Modo: Autónomo", self._toggle_policy,
            BG_INPUT, ACCENT_GREEN, BG_HOVER, pad=(10, 5)
        )
        self.policy_btn.pack(side="right", padx=4)

        self.pc_btn = self._button(
            top, "◈ PC: ON", self._toggle_pc_tools,
            BG_INPUT, ACCENT_CYAN, BG_HOVER, pad=(10, 5)
        )
        self.pc_btn.pack(side="right", padx=4)

        self.remote_btn = self._button(
            top, "⇄ Remoto: OFF", self._toggle_remote,
            BG_INPUT, FG_MUTED, BG_HOVER, pad=(10, 5)
        )
        self.remote_btn.pack(side="right", padx=4)

    def _build_composer(self, parent):
        outer = tk.Frame(parent, bg=BG_MAIN, pady=12)
        outer.pack(fill="x", side="bottom")
        self.composer_outer = outer

        # Contenedor estilo Antigravity (tono verde muy oscuro con borde sutil redondeado)
        composer = tk.Frame(
            outer, bg=BG_COMPOSER, highlightbackground=BORDER_COMPOSER,
            highlightthickness=1, bd=0
        )
        composer.pack(fill="x", padx=28)

        # Fila superior de contexto: 🖥 This Computer ▾    No Project ▾
        context = tk.Frame(composer, bg=BG_COMPOSER)
        context.pack(fill="x", padx=14, pady=(8, 2))

        this_pc_btn = tk.Label(
            context, text="◈ This Computer ▾", bg=BG_COMPOSER, fg=FG_MUTED,
            font=(FONT_UI, 8, "bold"), cursor="hand2"
        )
        this_pc_btn.pack(side="left")
        this_pc_btn.bind("<Button-1>", lambda _e: self._show_computer_menu(this_pc_btn))
        this_pc_btn.bind("<Enter>", lambda _e: this_pc_btn.config(fg=FG_TEXT))
        this_pc_btn.bind("<Leave>", lambda _e: this_pc_btn.config(fg=FG_MUTED))

        project_name = Path(self.scope.project_root).name if self.scope.mode == "project" else "No Project"
        self.scope_btn = tk.Label(
            context, text=f"{project_name} ▾", bg=BG_COMPOSER, fg=FG_ANTIGRAVITY_GREEN,
            font=(FONT_UI, 8, "bold"), cursor="hand2", padx=12
        )
        self.scope_btn.pack(side="left")
        self.scope_btn.bind("<Button-1>", lambda _e: self._toggle_scope())
        self.scope_btn.bind("<Enter>", lambda _e: self.scope_btn.config(fg="#80ED99"))
        self.scope_btn.bind("<Leave>", lambda _e: self.scope_btn.config(fg=FG_ANTIGRAVITY_GREEN))

        self.composer_status = tk.Label(
            context, text="", bg=BG_COMPOSER, fg=FG_MUTED, font=(FONT_UI, 8)
        )
        self.composer_status.pack(side="right")

        # Área de entrada con el placeholder exacto: "Ask anything, @ to mention, / for actions"
        self.input_text = tk.Text(
            composer, height=2, bg=BG_COMPOSER, fg=FG_TEXT, font=(FONT_UI, 10),
            relief="flat", padx=12, pady=6, insertbackground=ACCENT_CYAN,
            wrap="word", undo=True, bd=0, highlightthickness=0
        )
        self.input_text.pack(fill="x", padx=4)
        self.input_text.tag_config(
            "placeholder", foreground="#4F6657", font=(FONT_UI, 10, "italic")
        )

        # Fila inferior de controles: +  ✦ Modelo ⏱ ▾   ...   🛡 Turbo ▾  🎙  ➔
        bottom = tk.Frame(composer, bg=BG_COMPOSER)
        bottom.pack(fill="x", padx=12, pady=(4, 10))

        # Botón '+' (acciones y adjuntar)
        self.plus_btn = tk.Label(
            bottom, text="+", bg=BG_COMPOSER, fg=FG_MUTED,
            font=(FONT_UI, 12, "bold"), cursor="hand2", padx=6
        )
        self.plus_btn.pack(side="left")
        self.plus_btn.bind("<Button-1>", lambda _e: self._show_plus_menu())
        self.plus_btn.bind("<Enter>", lambda _e: self.plus_btn.config(fg=FG_TEXT))
        self.plus_btn.bind("<Leave>", lambda _e: self.plus_btn.config(fg=FG_MUTED))

        # Selector de modelo: ✦ Modelo ⏱ ▾
        model_pill = tk.Frame(bottom, bg=BG_COMPOSER, cursor="hand2")
        model_pill.pack(side="left", padx=(8, 0))

        star_lbl = tk.Label(
            model_pill, text="✦", bg=BG_COMPOSER, fg=ACCENT_CYAN,
            font=(FONT_UI, 10, "bold")
        )
        star_lbl.pack(side="left")

        self.model_name_label = tk.Label(
            model_pill, text="Gemini 4 Hydrogen Medium", bg=BG_COMPOSER, fg=FG_TEXT,
            font=(FONT_UI, 9, "bold"), padx=4
        )
        self.model_name_label.pack(side="left")

        speed_lbl = tk.Label(
            model_pill, text="▾", bg=BG_COMPOSER, fg="#F59E0B",
            font=(FONT_UI, 8)
        )
        speed_lbl.pack(side="left")

        for w in (model_pill, star_lbl, self.model_name_label, speed_lbl):
            w.bind("<Button-1>", lambda _e: self._open_models_dialog())
            w.bind("<Enter>", lambda _e: self.model_name_label.config(fg="#80ED99"))
            w.bind("<Leave>", lambda _e: self.model_name_label.config(fg=FG_TEXT))

        # Enlace de compatibilidad con código existente
        self.model_btn = self.model_name_label
        self.model_label = self.model_name_label

        # Controles derecha: ➔ (Envío circular) + 🎙 + 🛡 Turbo ▾ + ■
        send_circle = tk.Frame(
            bottom, bg="#1E382B", padx=6, pady=3, cursor="hand2",
            highlightbackground="#2D5A42", highlightthickness=1
        )
        send_circle.pack(side="right", padx=(8, 0))

        self.send_btn = tk.Label(
            send_circle, text="→", bg="#1E382B", fg="#52B788",
            font=(FONT_UI, 11, "bold"), cursor="hand2"
        )
        self.send_btn.pack()

        for w in (send_circle, self.send_btn):
            w.bind("<Button-1>", lambda _e: self._send_message())
            w.bind("<Enter>", lambda _e: [send_circle.config(bg="#2D5A42"), self.send_btn.config(fg="#FFFFFF")])
            w.bind("<Leave>", lambda _e: [send_circle.config(bg="#1E382B"), self.send_btn.config(fg="#52B788")])

        # Botón de micrófono / voz
        self.voice_btn = tk.Label(
            bottom, text="Voz", bg=BG_COMPOSER, fg=FG_MUTED,
            font=(FONT_UI, 9, "bold"), cursor="hand2", padx=6
        )
        self.voice_btn.pack(side="right", padx=4)
        self.voice_btn.bind("<Button-1>", lambda _e: self._toggle_voice())
        self.voice_btn.bind("<Enter>", lambda _e: self.voice_btn.config(fg=FG_TEXT))
        self.voice_btn.bind("<Leave>", lambda _e: self.voice_btn.config(fg=FG_MUTED if not self.voice_enabled else ACCENT_GREEN))

        # Botón Turbo / Modo
        self.turbo_btn = tk.Label(
            bottom, text="▸ Turbo ▾", bg=BG_COMPOSER, fg=FG_ANTIGRAVITY_GREEN,
            font=(FONT_UI, 9, "bold"), cursor="hand2", padx=6
        )
        self.turbo_btn.pack(side="right", padx=4)
        self.turbo_btn.bind("<Button-1>", lambda _e: self._toggle_policy())
        self.turbo_btn.bind("<Enter>", lambda _e: self.turbo_btn.config(fg="#80ED99"))
        self.turbo_btn.bind("<Leave>", lambda _e: self.turbo_btn.config(fg=FG_ANTIGRAVITY_GREEN if self.registry.review_policy == "auto" else ACCENT_YELLOW))

        # Botón pequeño de emergencia
        self.stop_small = tk.Label(
            bottom, text="■", bg=BG_COMPOSER, fg=ACCENT_RED,
            font=(FONT_UI, 9, "bold"), cursor="hand2", padx=4
        )
        self.stop_small.pack(side="right", padx=2)
        self.stop_small.bind("<Button-1>", lambda _e: self._emergency_stop())

    def _show_computer_menu(self, widget):
        menu = tk.Menu(
            self.root, tearoff=0, bg=BG_PANEL, fg=FG_TEXT,
            activebackground=ACCENT_PURPLE, activeforeground="#FFFFFF", bd=0,
        )
        menu.add_command(label="◈ Control de PC: Activar/Desactivar", command=self._toggle_pc_tools)
        menu.add_command(label="◉ Verificación visual automática", command=lambda: self._set_auto_verify(not self.auto_verify_enabled))
        menu.add_command(label="◎ Tomar captura de pantalla ahora", command=self._on_rail_gallery)
        menu.add_separator()
        menu.add_command(label="◆ Cambiar carpeta de trabajo…", command=self._choose_project)
        try:
            x = widget.winfo_rootx()
            y = widget.winfo_rooty() - 110
            menu.tk_popup(x, max(0, y))
        finally:
            menu.grab_release()

    def _show_plus_menu(self):
        menu = tk.Menu(
            self.root, tearoff=0, bg=BG_PANEL, fg=FG_TEXT,
            activebackground=ACCENT_PURPLE, activeforeground="#FFFFFF", bd=0,
        )
        menu.add_command(label="Nueva conversación", command=self._new_conversation)
        menu.add_command(label="Limpiar pantalla", command=self._clear_screen)
        menu.add_separator()
        menu.add_command(label="Configurar modelos…", command=self._open_models_dialog)
        menu.add_command(label="Activar/desactivar voz", command=self._toggle_voice)
        menu.add_command(label="Control remoto (QR)", command=self._show_remote_qr)
        try:
            x = self.plus_btn.winfo_rootx()
            y = self.plus_btn.winfo_rooty() - 170
            menu.tk_popup(x, max(0, y))
        finally:
            menu.grab_release()

    def _build_start_screen(self, parent):
        # Contenedor con fondo azul oscuro profundo estilo Gemini web
        parent.configure(bg=BG_GEMINI)

        center = tk.Frame(parent, bg=BG_GEMINI)
        center.place(relx=0.5, rely=0.45, anchor="center")

        # Título grande exactamente como en Gemini web: "¿Por dónde empezamos?"
        title_lbl = tk.Label(
            center, text="¿Por dónde empezamos?", bg=BG_GEMINI, fg="#E2E8F0",
            font=(FONT_UI, 28, "normal")
        )
        title_lbl.pack(pady=(0, 24))

        # Píldora alargada / Pill central de entrada
        pill = tk.Frame(
            center, bg=BG_GEMINI_PILL, padx=14, pady=8,
            highlightbackground=BORDER_GEMINI_PILL, highlightthickness=1
        )
        pill.pack(ipadx=4)

        # Botón '+' a la izquierda
        plus_lbl = tk.Label(
            pill, text="+", bg=BG_GEMINI_PILL, fg=FG_MUTED,
            font=(FONT_UI, 12, "bold"), cursor="hand2", padx=6
        )
        plus_lbl.pack(side="left")
        plus_lbl.bind("<Button-1>", lambda _e: self._show_plus_menu())
        plus_lbl.bind("<Enter>", lambda _e: plus_lbl.config(fg=FG_TEXT))
        plus_lbl.bind("<Leave>", lambda _e: plus_lbl.config(fg=FG_MUTED))

        # Campo de texto de la píldora central
        self.gemini_input = tk.Entry(
            pill, bg=BG_GEMINI_PILL, fg=FG_TEXT, insertbackground=ACCENT_CYAN,
            relief="flat", font=(FONT_UI, 11), width=32, bd=0
        )
        self.gemini_input.pack(side="left", padx=10, ipady=4)
        self._gemini_placeholder_active = False
        self._show_gemini_placeholder()

        self.gemini_input.bind("<FocusIn>", lambda _e: self._hide_gemini_placeholder())
        self.gemini_input.bind("<FocusOut>", lambda _e: self._show_gemini_placeholder())
        self.gemini_input.bind("<Return>", lambda _e: self._send_from_gemini())

        # Controles a la derecha de la píldora: Modelo ("Automático ▾") + Micrófono
        self.gemini_model_btn = tk.Label(
            pill, text="Automático ▾", bg=BG_GEMINI_PILL, fg=FG_MUTED,
            font=(FONT_UI, 9), cursor="hand2", padx=8
        )
        self.gemini_model_btn.pack(side="left")
        self.gemini_model_btn.bind("<Button-1>", lambda _e: self._open_models_dialog())
        self.gemini_model_btn.bind("<Enter>", lambda _e: self.gemini_model_btn.config(fg=FG_TEXT))
        self.gemini_model_btn.bind("<Leave>", lambda _e: self.gemini_model_btn.config(fg=FG_MUTED))

        self.gemini_mic_btn = tk.Label(
            pill, text="Voz", bg=BG_GEMINI_PILL, fg=FG_MUTED,
            font=(FONT_UI, 9, "bold"), cursor="hand2", padx=6
        )
        self.gemini_mic_btn.pack(side="left")
        self.gemini_mic_btn.bind("<Button-1>", lambda _e: self._toggle_voice())
        self.gemini_mic_btn.bind("<Enter>", lambda _e: self.gemini_mic_btn.config(fg=FG_TEXT))
        self.gemini_mic_btn.bind("<Leave>", lambda _e: self.gemini_mic_btn.config(fg=FG_MUTED))

        # Toggle de cápsula inferior: [ Chat ]   [ Tarea ]
        mode_pill = tk.Frame(
            center, bg="#0F141C", padx=4, pady=4,
            highlightbackground="#1E2636", highlightthickness=1
        )
        mode_pill.pack(pady=(16, 0))

        self.toggle_chat_btn = tk.Label(
            mode_pill, text="Chat", bg="#1E293B", fg="#FFFFFF",
            font=(FONT_UI, 9, "bold"), padx=16, pady=4, cursor="hand2"
        )
        self.toggle_chat_btn.pack(side="left")

        self.toggle_task_btn = tk.Label(
            mode_pill, text="Tarea", bg="#0F141C", fg=FG_MUTED,
            font=(FONT_UI, 9), padx=16, pady=4, cursor="hand2"
        )
        self.toggle_task_btn.pack(side="left")

        self.toggle_chat_btn.bind("<Button-1>", lambda _e: self._set_gemini_mode("chat"))
        self.toggle_task_btn.bind("<Button-1>", lambda _e: self._set_gemini_mode("task"))

    def _show_gemini_placeholder(self):
        if not self.gemini_input.get().strip() and not self._gemini_placeholder_active:
            self._gemini_placeholder_active = True
            self.gemini_input.delete(0, tk.END)
            self.gemini_input.insert(0, GEMINI_PLACEHOLDER)
            self.gemini_input.config(fg=FG_MUTED)

    def _hide_gemini_placeholder(self):
        if self._gemini_placeholder_active:
            self._gemini_placeholder_active = False
            self.gemini_input.delete(0, tk.END)
            self.gemini_input.config(fg=FG_TEXT)

    def _send_from_gemini(self):
        if self._gemini_placeholder_active:
            return "break"
        text = self.gemini_input.get().strip()
        if not text:
            return "break"
        self.gemini_input.delete(0, tk.END)
        self._start_turn(text)
        return "break"

    def _use_suggestion(self, text: str):
        if hasattr(self, "gemini_input") and self.start_frame.winfo_ismapped():
            self._hide_gemini_placeholder()
            self.gemini_input.delete(0, tk.END)
            self.gemini_input.insert(0, text)
            self.gemini_input.focus_set()
        else:
            self._hide_placeholder()
            self.input_text.delete("1.0", tk.END)
            self.input_text.insert("1.0", text)
            self.input_text.focus_set()
            self._auto_resize_input()

    def _set_gemini_mode(self, mode: str):
        if mode == "chat":
            self.toggle_chat_btn.config(bg="#1E293B", fg="#FFFFFF", font=(FONT_UI, 9, "bold"))
            self.toggle_task_btn.config(bg="#0F141C", fg=FG_MUTED, font=(FONT_UI, 9))
            self._set_pc_tools(False)
            self._set_status("Modo Chat activado (asistente conversacional)", ACCENT_CYAN)
        else:
            self.toggle_task_btn.config(bg="#1E293B", fg="#FFFFFF", font=(FONT_UI, 9, "bold"))
            self.toggle_chat_btn.config(bg="#0F141C", fg=FG_MUTED, font=(FONT_UI, 9))
            self._set_pc_tools(True)
            self._set_status("Modo Tarea activado (control autónomo de PC)", ACCENT_GREEN)

    def _update_empty_state(self):
        if not hasattr(self, "start_frame"):
            return
        # ScrolledText crea un frame interno: hay que ocultar ese frame,
        # no el widget Text (que vive dentro de él).
        chat_widget = getattr(self.chat_box, "frame", self.chat_box)
        if getattr(self, "_empty", True):
            # En la pantalla de inicio solo se usa la píldora superior.
            self.composer_outer.pack_forget()
            chat_widget.pack_forget()
            self.start_frame.pack(fill="both", expand=True)
        else:
            # Al enviar el primer mensaje aparece el compositor inferior.
            self.start_frame.pack_forget()
            if not self.composer_outer.winfo_ismapped():
                self.composer_outer.pack(
                    fill="x", side="bottom", before=self.chat_area
                )
            chat_widget.pack(fill="both", expand=True)

    def _mark_conversation_started(self):
        if getattr(self, "_empty", False):
            self._empty = False
            self._update_empty_state()

    def _build_chat_context_menu(self):
        self._chat_menu = tk.Menu(
            self.root, tearoff=0, bg=BG_PANEL, fg=FG_TEXT,
            activebackground=ACCENT_PURPLE, activeforeground="#FFFFFF", bd=0
        )
        self._chat_menu.add_command(label="Copiar selección", command=self._copy_chat_selection)
        self._chat_menu.add_command(label="Seleccionar todo", command=self._select_all_chat)
        self.chat_box.bind("<Button-3>", self._show_chat_menu)

    def _show_chat_menu(self, event):
        try:
            self._chat_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self._chat_menu.grab_release()

    def _copy_chat_selection(self):
        try:
            selected = self.chat_box.get("sel.first", "sel.last")
            self.root.clipboard_clear()
            self.root.clipboard_append(selected)
        except tk.TclError:
            pass

    def _select_all_chat(self):
        self.chat_box.tag_add("sel", "1.0", "end")

    # ------------------------------------------
    # HISTORIAL DE CONVERSACIONES
    # ------------------------------------------

    def _load_history(self):
        try:
            if HISTORY_FILE.exists():
                data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    self._chats = [
                        c for c in data
                        if isinstance(c, dict) and c.get("id")
                    ]
        except Exception:
            self._chats = []
        self._chats = self._chats[:40]

    def _save_history(self):
        try:
            HISTORY_DIR.mkdir(parents=True, exist_ok=True)
            tmp = HISTORY_FILE.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self._chats, ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            os.replace(tmp, HISTORY_FILE)
        except Exception:
            pass

    def _find_chat(self, chat_id: str) -> Optional[Dict[str, Any]]:
        for chat in self._chats:
            if chat.get("id") == chat_id:
                return chat
        return None

    @staticmethod
    def _truncate(text: str, limit: int) -> str:
        text = " ".join(str(text).split())
        return text if len(text) <= limit else text[: limit - 1] + "…"

    def _title_from(self, text: str) -> str:
        return self._truncate(text, 46) or "Nuevo chat"

    def _serializable_messages(self) -> List[Dict[str, str]]:
        result: List[Dict[str, str]] = []
        for message in self.messages:
            role = message.get("role")
            content = message.get("content")
            if role not in ("user", "assistant"):
                continue
            if not isinstance(content, str) or not content.strip():
                continue
            result.append({"role": role, "content": content})
        return result

    def _refresh_history(self, *_args):
        if not hasattr(self, "_history_list"):
            return
        for child in self._history_list.winfo_children():
            child.destroy()

        query = ""
        try:
            if not getattr(self, "_search_placeholder_active", False):
                query = self.history_search.get().strip().lower()
        except Exception:
            pass

        shown = 0
        for chat in self._chats:
            title = str(chat.get("title") or "Nuevo chat")
            if query and query not in title.lower():
                continue
            shown += 1
            active = chat.get("id") == self._active_chat_id
            row_bg = BG_HOVER if active else BG_SIDEBAR
            row = tk.Frame(
                self._history_list, bg=row_bg, cursor="hand2",
            )
            row.pack(fill="x", padx=2, pady=1)

            icon = tk.Label(
                row, text="▸", bg=row_bg,
                fg=ACCENT_CYAN if active else FG_MUTED, font=(FONT_UI, 9),
            )
            icon.pack(side="left", padx=(8, 4), pady=6)
            label = tk.Label(
                row, text=self._truncate(title, 27), bg=row_bg,
                fg=FG_TEXT if active else FG_MUTED, font=(FONT_UI, 9),
                anchor="w",
            )
            label.pack(side="left", fill="x", expand=True, pady=6)

            for widget in (row, icon, label):
                widget.bind(
                    "<Button-1>",
                    lambda _e, cid=chat["id"]: self._load_chat(cid),
                )
                widget.bind(
                    "<Button-3>",
                    lambda e, cid=chat["id"]: self._show_history_menu(e, cid),
                )
                widget.bind("<MouseWheel>", self._scroll_history)

        if not shown:
            tk.Label(
                self._history_list,
                text="Aún no hay conversaciones",
                bg=BG_SIDEBAR, fg=FG_MUTED, font=(FONT_UI, 8),
            ).pack(anchor="w", padx=10, pady=8)

        try:
            self._history_canvas.yview_moveto(0)
        except Exception:
            pass

    def _show_history_menu(self, event, chat_id: str):
        chat = self._find_chat(chat_id)
        if not chat:
            return
        menu = tk.Menu(
            self.root, tearoff=0, bg=BG_PANEL, fg=FG_TEXT,
            activebackground=ACCENT_PURPLE, activeforeground="#FFFFFF", bd=0,
        )
        menu.add_command(label="Abrir", command=lambda: self._load_chat(chat_id))
        menu.add_command(label="Eliminar", command=lambda: self._delete_chat(chat_id))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _load_chat(self, chat_id: str):
        if self._busy:
            messagebox.showinfo(
                "Respuesta en curso",
                "Detén la respuesta actual antes de abrir otra conversación.",
                parent=self.root,
            )
            return
        chat = self._find_chat(chat_id)
        if not chat:
            return

        stored = [
            m for m in chat.get("messages", [])
            if isinstance(m, dict) and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str)
        ]

        self._active_chat_id = chat_id
        self._init_messages()
        for message in stored:
            self.messages.append({
                "role": message["role"],
                "content": message["content"],
            })

        self._clear_screen_content()
        self._empty = not bool(stored)
        for message in stored:
            if message["role"] == "user":
                self._append_user(message["content"])
            else:
                self._append_assistant(message["content"])
                self._remote_publish({
                    "type": "assistant_end",
                    "text": message["content"],
                    "speak": False,
                })

        self._update_empty_state()
        self.chat_title_label.config(text=chat.get("title") or "Nuevo chat")
        self._refresh_history()
        self._remote_publish({"type": "clear"})
        self._set_status("Conversación cargada", ACCENT_GREEN)

    def _delete_chat(self, chat_id: str):
        chat = self._find_chat(chat_id)
        if not chat:
            return
        if self._busy:
            messagebox.showinfo(
                "Respuesta en curso",
                "Detén la respuesta actual antes de eliminar una conversación.",
                parent=self.root,
            )
            return
        title = chat.get("title") or "esta conversación"
        if not messagebox.askyesno(
            "Eliminar conversación",
            f"¿Eliminar «{title}»?",
            parent=self.root,
        ):
            return

        self._chats = [c for c in self._chats if c.get("id") != chat_id]
        self._save_history()
        if self._active_chat_id == chat_id:
            self._new_conversation()
        else:
            self._refresh_history()

    def _ensure_active_chat(self, text: str):
        if self._active_chat_id:
            chat = self._find_chat(self._active_chat_id)
            if chat:
                return
        chat_id = uuid.uuid4().hex[:12]
        title = self._title_from(text)
        chat = {
            "id": chat_id,
            "title": title,
            "messages": [],
            "created": time.time(),
            "updated": time.time(),
        }
        self._chats.insert(0, chat)
        self._active_chat_id = chat_id
        if hasattr(self, "chat_title_label"):
            self.chat_title_label.config(text=title)
        self._save_history()
        self._refresh_history()

    def _sync_active_chat(self):
        if not self._active_chat_id:
            return
        chat = self._find_chat(self._active_chat_id)
        if not chat:
            return
        messages = self._serializable_messages()
        if not messages:
            return
        chat["messages"] = messages
        chat["updated"] = time.time()
        first_user = next(
            (m["content"] for m in messages if m.get("role") == "user"), ""
        )
        if first_user and not chat.get("title"):
            chat["title"] = self._title_from(first_user)
        self._save_history()
        self._refresh_history()
        if hasattr(self, "chat_title_label"):
            self.chat_title_label.config(text=chat.get("title") or "Nuevo chat")

    # ------------------------------------------
    # ATAJOS
    # ------------------------------------------

    def _bind_shortcuts(self):
        self.root.bind("<Control-n>", lambda _e: self._shortcut(self._new_conversation))
        self.root.bind("<Control-l>", lambda _e: self._shortcut(self._clear_screen))
        self.root.bind("<Control-r>", lambda _e: self._shortcut(self._show_remote_qr))
        self.root.bind("<Control-q>", lambda _e: self._shortcut(self._on_close))
        self.root.bind("<Escape>", self._on_escape_key)

        self.input_text.bind("<Return>", self._on_enter_key)
        self.input_text.bind("<Control-Return>", self._on_enter_key)
        self.input_text.bind("<KeyRelease>", lambda _e: self.root.after(0, self._auto_resize_input))
        self.input_text.bind("<FocusIn>", self._on_input_focus_in)
        self.input_text.bind("<FocusOut>", self._on_input_focus_out)

        try:
            keyboard.add_hotkey("esc", self._on_global_esc)
        except Exception:
            pass

    def _shortcut(self, fn):
        fn()
        return "break"

    def _on_escape_key(self, _event):
        if self._busy or self.pc_session.is_controlling:
            self._emergency_stop()
            return "break"
        return None

    def _on_global_esc(self):
        if self._busy or self.pc_session.is_controlling:
            self.root.after(0, self._emergency_stop)

    def _on_enter_key(self, event):
        if event.state & 0x1:  # Shift+Enter -> salto de línea
            return None
        self._send_message()
        return "break"

    def _on_input_focus_in(self, _event):
        self._hide_placeholder()

    def _on_input_focus_out(self, _event):
        self._show_placeholder()

    # ------------------------------------------
    # PLACEHOLDER Y AUTO-REDIMENSIÓN
    # ------------------------------------------

    def _show_placeholder(self):
        if self._placeholder_active:
            return
        if not self.input_text.get("1.0", "end-1c").strip():
            self.input_text.insert("1.0", INPUT_PLACEHOLDER, "placeholder")
            self._placeholder_active = True
            self.input_text.config(height=2)

    def _hide_placeholder(self):
        if self._placeholder_active:
            self.input_text.delete("1.0", "end")
            self._placeholder_active = False

    def _auto_resize_input(self):
        if self._placeholder_active:
            return
        content = self.input_text.get("1.0", "end-1c")
        lines = content.count("\n") + 1
        self.input_text.config(height=max(1, min(lines, 7)))

    # ------------------------------------------
    # RENDERIZADO DEL CHAT
    # ------------------------------------------

    def _append_log(self, tag: str, text: str):
        at_bottom = self.chat_box.yview()[1] > 0.995
        self.chat_box.config(state="normal")
        self.chat_box.insert(tk.END, text, tag)
        self.chat_box.config(state="disabled")
        if at_bottom:
            self.chat_box.see(tk.END)

    def _append_gap(self):
        if self.chat_box.get("end-2c", "end-1c") not in ("", "\n"):
            self._append_log("body", "\n")

    def _append_system(self, text: str):
        self._mark_conversation_started()
        self._append_log("system", text)
        self._remote_publish({"type": "chat", "tag": "system", "text": text})

    def _append_error(self, text: str):
        self._mark_conversation_started()
        self._append_log("error", text)
        self._remote_publish({"type": "chat", "tag": "error", "text": text.strip()})

    def _append_error_report(self, detail: str, hint: str):
        """Muestra un error del modelo con su detalle técnico y una pista de acción."""
        self._mark_conversation_started()
        headline = "\n✖ No se recibió respuesta del modelo.\n"
        self._append_log("error", headline)
        self._append_log("error_detail", f"   Detalle: {detail}\n")
        self._append_log("error_hint", f"   {hint}\n")
        self._remote_publish(
            {
                "type": "chat",
                "tag": "error",
                "text": f"{headline.strip()}\nDetalle: {detail}\n{hint}",
            }
        )

    def _append_success(self, text: str):
        self._mark_conversation_started()
        self._append_log("success", text)
        self._remote_publish({"type": "chat", "tag": "success", "text": text.strip()})

    def _append_user(self, text: str):
        self._mark_conversation_started()
        self._append_gap()
        self._append_log("user_name", "Tú\n")
        self._append_markdown(text, "body")
        self._remote_publish({"type": "user", "text": text})

    def _append_assistant(self, content: str):
        self._mark_conversation_started()
        self._append_gap()
        self._append_log("assistant_name", "Ghost AI\n")
        self._append_markdown(content, "body")

    def _append_tool_call(self, name: str, args: Dict[str, Any]):
        try:
            preview = json.dumps(args, ensure_ascii=False)
        except Exception:
            preview = str(args)
        if len(preview) > 120:
            preview = preview[:117] + "…"
        self._append_log("tool", f"▸ {name}({preview})\n")
        self._remote_publish({
            "type": "chat", "tag": "tool",
            "text": f"→ {name}({preview})",
        })

    def _append_tool_result(self, result: str):
        res = " ".join(str(result).split())
        if len(res) > 160:
            res = res[:157] + "…"
        upper = res.upper()
        if upper.startswith(("ERROR", "CANCELADO")):
            tag = "error"
        elif upper.startswith(("ÉXITO", "EXITO")):
            tag = "success"
        else:
            tag = "toolresult"
        self._append_log(tag, f"   → {res}\n")
        self._remote_publish({"type": "chat", "tag": tag, "text": f"→ {res}"})

    def _append_markdown(self, text: str, base_tag: str = "body"):
        """Renderiza Markdown ligero (código, negritas, listas, títulos) con etiquetas de Tk."""
        at_bottom = self.chat_box.yview()[1] > 0.995
        self.chat_box.config(state="normal")
        try:
            self._render_markdown_lines(text.replace("\r\n", "\n"), base_tag)
        finally:
            self.chat_box.config(state="disabled")
            if at_bottom:
                self.chat_box.see(tk.END)

    def _render_markdown_lines(self, text: str, base_tag: str):
        in_code = False
        code_buf: List[str] = []

        for line in text.split("\n"):
            stripped = line.strip()

            if stripped.startswith("```"):
                if in_code:
                    self._insert_code_block("\n".join(code_buf))
                    in_code = False
                    code_buf = []
                else:
                    in_code = True
                    code_buf = []
                continue

            if in_code:
                code_buf.append(line)
                continue

            heading = re.match(r"^(#{1,6})\s+(.*)$", line)
            if heading:
                self._insert_inline(heading.group(2), "bold")
                self.chat_box.insert(tk.END, "\n", base_tag)
                continue

            bullet = re.match(r"^(\s*)[-*+]\s+(.*)$", line)
            if bullet:
                indent = "  " * (len(bullet.group(1)) // 2)
                self.chat_box.insert(tk.END, indent + "• ", "bullet")
                self._insert_inline(bullet.group(2), base_tag)
                self.chat_box.insert(tk.END, "\n", base_tag)
                continue

            numbered = re.match(r"^(\s*)(\d+\.)\s+(.*)$", line)
            if numbered:
                self.chat_box.insert(tk.END, f"{numbered.group(2)} ", "bold")
                self._insert_inline(numbered.group(3), base_tag)
                self.chat_box.insert(tk.END, "\n", base_tag)
                continue

            self._insert_inline(line, base_tag)
            self.chat_box.insert(tk.END, "\n", base_tag)

        if in_code and code_buf:
            self._insert_code_block("\n".join(code_buf))

    def _insert_code_block(self, code: str):
        self.chat_box.insert(tk.END, "\n", "body")
        self.chat_box.insert(tk.END, "  " + code.replace("\n", "\n  ") + "\n", "codeblock")
        self.chat_box.insert(tk.END, "\n", "body")

    def _insert_inline(self, text: str, base_tag: str):
        pattern = re.compile(r"(`[^`]+`|\*\*[^*]+\*\*|__[^_]+__|\*[^*\n]+\*|_[^_\n]+_)")
        pos = 0
        for match in pattern.finditer(text):
            if match.start() > pos:
                self.chat_box.insert(tk.END, text[pos:match.start()], base_tag)
            token = match.group(0)
            if token.startswith("`"):
                self.chat_box.insert(tk.END, token[1:-1], "inlinecode")
            elif token.startswith("**") or token.startswith("__"):
                self.chat_box.insert(tk.END, token[2:-2], "bold")
            else:
                self.chat_box.insert(tk.END, token[1:-1], "italic")
            pos = match.end()
        if pos < len(text):
            self.chat_box.insert(tk.END, text[pos:], base_tag)

    # ------------------------------------------
    # STREAMING EN VIVO
    # ------------------------------------------

    def _enqueue_stream_token(self, text: str):
        """Callback del motor (hilo del agente): encola tokens de forma segura."""
        self._ui_queue.put(("stream", text))

    def _on_stream_chunk(self, text: str):
        self._mark_conversation_started()
        if not self._stream_started:
            self._stream_started = True
            self._stream_buffer = []
            self._append_gap()
            self._append_log("assistant_name", "Ghost AI\n")
            self._stream_start_index = self.chat_box.index("end-1c")
        self._stream_buffer.append(text)
        self._append_log("body", text)
        self._remote_publish({"type": "assistant_delta", "text": text})

    def _on_stream_end(self, content: Optional[str], speak: bool):
        final_text = ""
        if self._stream_started:
            final_text = content if content else "".join(self._stream_buffer)
            if self._stream_start_index:
                self.chat_box.config(state="normal")
                try:
                    self.chat_box.delete(self._stream_start_index, "end-1c")
                except tk.TclError:
                    pass
                self.chat_box.config(state="disabled")
            if final_text:
                self._append_markdown(final_text, "body")
            if speak and final_text:
                self._last_assistant_text = final_text
                if self.voice_enabled:
                    self.voice.say(final_text)
        else:
            final_text = content or ""
            if content:
                self._append_assistant(content)
                if speak:
                    self._last_assistant_text = content
                    if self.voice_enabled:
                        self.voice.say(content)

        if final_text:
            self._remote_publish({"type": "assistant_end", "text": final_text, "speak": bool(speak)})

        self._stream_started = False
        self._stream_start_index = None
        self._stream_buffer = []

    # ------------------------------------------
    # ESTADO / INDICADORES
    # ------------------------------------------

    def _set_status(self, text: str, color: str = FG_MUTED):
        self.status_left.config(text=text, fg=color)

    def _on_model_retry(self, attempt: int, total: int, error: str, delay: float):
        """Callback del modelo (hilo del agente): muestra el reintento en el chat."""
        self._ui(
            self._append_system,
            f"⚠ Error del modelo: {error}\n"
            f"   Reintentando {attempt}/{total} en {delay:.0f}s…\n",
        )
        self._ui(
            self._set_status,
            f"Reintentando {attempt}/{total} con el modelo…",
            ACCENT_YELLOW,
        )

    def _idle_status(self):
        model = self.model_manager.active_model
        if model:
            mode = "✦ " if self.model_manager.is_random_free_mode else ""
            self._set_status(f"● {mode}Modelo: {model}", ACCENT_GREEN)
        else:
            self._set_status("● Sin modelo configurado", ACCENT_RED)

    def _start_thinking(self):
        self._thinking_phase = 0
        self._tick_thinking()

    def _tick_thinking(self):
        if not self._busy:
            return
        dots = "·" * (1 + (self._thinking_phase % 3))
        self._set_status(f"● Pensando{dots}", ACCENT_CYAN)
        self._thinking_phase += 1
        self._thinking_job = self.root.after(400, self._tick_thinking)

    def _stop_thinking(self):
        if self._thinking_job:
            try:
                self.root.after_cancel(self._thinking_job)
            except Exception:
                pass
            self._thinking_job = None
        self._idle_status()

    def _ui(self, fn, *args, **kwargs):
        """Encola una actualización de UI desde el hilo del agente (thread-safe)."""
        self._ui_queue.put(("call", fn, args, kwargs))

    def _start_ui_poller(self):
        if not self._ui_polling:
            self._ui_polling = True
            self.root.after(15, self._poll_ui_queue)

    def _poll_ui_queue(self):
        try:
            while True:
                event = self._ui_queue.get_nowait()
                self._handle_ui_event(event)
        except queue.Empty:
            pass

        # Sondeo permanente: los eventos también llegan fuera de un turno
        # (confirmaciones, avisos del servidor remoto, etc.).
        self.root.after(15, self._poll_ui_queue)

    def _handle_ui_event(self, event: tuple):
        kind = event[0]
        try:
            if kind == "call":
                _, fn, args, kwargs = event
                fn(*args, **kwargs)
            elif kind == "stream":
                _, text = event
                self._on_stream_chunk(text)
            elif kind == "stream_end":
                _, content, speak = event
                self._on_stream_end(content, speak)
        except Exception:
            pass

    # ------------------------------------------
    # CONFIGURACIÓN / MODOS
    # ------------------------------------------

    def _init_messages(self):
        self.messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "Eres Ghost Agent (Versión App de Escritorio), un agente autónomo capaz de controlar "
                    "archivos, terminal y también la interfaz gráfica completa de la PC (mouse, teclado, ventanas y pantalla).\n\n"
                    "CAPACIDADES DE CONTROL DE PC:\n"
                    "- `pc_screenshot`: Toma una captura de pantalla para ver qué hay en el escritorio. Úsala SIEMPRE antes de hacer clic en elementos visuales que no conozcas.\n"
                    "- En el resultado de `pc_screenshot` fíjate en 'Pantalla real' (tamaño de las coordenadas del mouse) e 'Imagen enviada'. Si no coinciden, convierte lo que ves en la imagen con los factores indicados antes de usar `pc_mouse_*`; si hay región, suma su origen left/top.\n"
                    "- `pc_window_list` / `pc_window_focus`: Lista o enfoca ventanas abiertas.\n"
                    "- `pc_mouse_move`, `pc_mouse_click`, `pc_mouse_drag`, `pc_mouse_scroll`: Controlan el cursor.\n"
                    "- `pc_keyboard_type`, `pc_keyboard_press`, `pc_keyboard_hotkey`: Controlan el teclado.\n"
                    "- Al usar cualquier herramienta `pc_*`, los bordes de la pantalla brillan y el cursor cambia automáticamente.\n"
                    "- También cuentas con `read_file`, `multi_edit`, `file_search`, `bash`, `process_list`, `process_logs` y `process_kill`.\n"
                    "Sé preciso, verifica visualmente con `pc_screenshot` cuando operes la PC y explica brevemente lo que hiciste. "
                    "Si el usuario pulsa ESC o Detener, la acción se cancela: no insistas ni repitas la operación."
                ),
            }
        ]

    def _current_schemas(self) -> List[Dict[str, Any]]:
        if self.pc_tools_enabled:
            return self.registry.schemas
        return [s for s in self.registry.schemas if not s["function"]["name"].startswith("pc_")]

    def _confirm_required(self, name: str) -> bool:
        if self.registry.review_policy != "ask":
            return False
        if name in ("multi_edit", "bash", "subagent_run"):
            return True
        return name.startswith("pc_") and name not in ("pc_screenshot", "pc_window_list")

    def _set_policy(self, autonomous: bool):
        self.registry.review_policy = "auto" if autonomous else "ask"
        self._menu_policy_var.set(autonomous)
        if autonomous:
            self.policy_btn.config(text="Modo: Autónomo", fg=ACCENT_GREEN)
            self.turbo_btn.config(text="▸ Turbo ▾", fg=ACCENT_GREEN)
        else:
            self.policy_btn.config(text="Modo: Confirmar", fg=ACCENT_YELLOW)
            self.turbo_btn.config(text="◆ Confirmar ▾", fg=ACCENT_YELLOW)
        self._set_status(
            "Modo autónomo activado" if autonomous else "Modo confirmación activado",
            ACCENT_GREEN if autonomous else ACCENT_YELLOW,
        )

    def _toggle_policy(self):
        self._set_policy(self.registry.review_policy != "auto")

    def _set_pc_tools(self, enabled: bool):
        self.pc_tools_enabled = enabled
        self._menu_pc_var.set(enabled)
        if enabled:
            self.pc_btn.config(text="◈ PC: ON", fg=ACCENT_CYAN)
            self._set_status("Herramientas de PC activadas", ACCENT_CYAN)
        else:
            self.pc_btn.config(text="◈ PC: OFF", fg=FG_MUTED)
            self.pc_session.stop_control()
            self._drop_context_screenshots()
            self._set_status("Herramientas de PC desactivadas", FG_MUTED)

    def _toggle_pc_tools(self):
        self._set_pc_tools(not self.pc_tools_enabled)

    def _set_auto_verify(self, enabled: bool):
        self.auto_verify_enabled = enabled
        self._menu_verify_var.set(enabled)
        self._set_status(
            "Verificación visual automática activada" if enabled else "Verificación visual automática desactivada",
            ACCENT_CYAN if enabled else FG_MUTED,
        )

    # ------------------------------------------
    # VOZ Y NOTIFICACIONES
    # ------------------------------------------

    def _set_voice(self, enabled: bool):
        self.voice_enabled = enabled
        self.voice.set_enabled(enabled)
        self._menu_voice_var.set(enabled)
        self.voice_btn.config(
            text="Voz ON" if enabled else "Voz",
            fg=ACCENT_GREEN if enabled else FG_MUTED,
        )
        self._set_status(
            "Voz activada: Ghost leerá sus respuestas" if enabled else "Voz desactivada",
            ACCENT_GREEN if enabled else FG_MUTED,
        )

    def _toggle_voice(self):
        self._set_voice(not self.voice_enabled)

    def _test_voice(self):
        self.voice.say("Hola, soy Ghost. La voz está funcionando correctamente.", force=True)
        self._set_status("Reproduciendo prueba de voz…", ACCENT_CYAN)

    def _set_notifications(self, enabled: bool):
        self.notifications_enabled = enabled
        self._menu_notify_var.set(enabled)
        self._set_status(
            "Notificaciones de escritorio activadas" if enabled else "Notificaciones desactivadas",
            ACCENT_GREEN if enabled else FG_MUTED,
        )

    def _test_notification(self):
        self._notify("Ghost App", "Las notificaciones están funcionando correctamente.")

    def _notify(self, title: str, message: str):
        if not self.notifications_enabled:
            return
        sent = False
        try:
            sent = self.notifier.notify(title, message)
        except Exception:
            sent = False
        if not sent:
            self._show_inapp_toast(title, message)
        try:
            if self.root.focus_displayof() is None:
                self._flash_taskbar()
        except Exception:
            pass

    def _flash_taskbar(self):
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            ctypes.windll.user32.FlashWindow(hwnd, True)
        except Exception:
            pass

    def _close_toast(self, toast: Optional[tk.Toplevel] = None):
        widget = toast or self._toast
        if widget is None:
            return
        try:
            if widget.winfo_exists():
                widget.destroy()
        except Exception:
            pass
        if self._toast is widget:
            self._toast = None

    def _show_inapp_toast(self, title: str, message: str):
        """Toast interno con el tema de la app; se usa si Windows no permite notificar."""
        self._close_toast()
        try:
            toast = tk.Toplevel(self.root)
            toast.overrideredirect(True)
            toast.attributes("-topmost", True)
            toast.configure(bg=ACCENT_CYAN)
            toast.attributes("-alpha", 0.0)

            body = tk.Frame(toast, bg=BG_PANEL, padx=14, pady=11)
            body.pack(fill="both", expand=True, padx=1, pady=1)

            header = tk.Frame(body, bg=BG_PANEL)
            header.pack(fill="x")

            tk.Label(
                header, text=f"◈ {title}", bg=BG_PANEL, fg=ACCENT_CYAN,
                font=(FONT_UI, 10, "bold"),
            ).pack(side="left")

            close_btn = tk.Label(
                header, text="✕", bg=BG_PANEL, fg=FG_MUTED,
                font=(FONT_UI, 10, "bold"), cursor="hand2",
            )
            close_btn.pack(side="right")
            close_btn.bind("<Button-1>", lambda _e: self._close_toast(toast))

            tk.Label(
                body, text=message, bg=BG_PANEL, fg=FG_TEXT,
                font=(FONT_UI, 9), wraplength=320, justify="left", anchor="w",
            ).pack(fill="x", pady=(6, 0))

            toast.update_idletasks()
            width, height = 356, 104
            x = self.root.winfo_rootx() + self.root.winfo_width() - width - 18
            y = self.root.winfo_rooty() + self.root.winfo_height() - height - 92
            toast.geometry(f"{width}x{height}+{max(0, x)}+{max(0, y)}")

            def _open_app(_event=None):
                self._close_toast(toast)
                try:
                    self.root.deiconify()
                    self.root.lift()
                    self.root.focus_force()
                except Exception:
                    pass

            for widget in (toast, body):
                widget.bind("<Button-1>", _open_app)

            def _fade_in(alpha=0.0):
                alpha = min(1.0, alpha + 0.15)
                try:
                    toast.attributes("-alpha", alpha)
                    if alpha < 0.95:
                        toast.after(20, lambda: _fade_in(alpha))
                except Exception:
                    pass

            _fade_in()
            toast.after(6000, lambda: self._close_toast(toast))
            self._toast = toast
        except Exception:
            self._toast = None

    # ------------------------------------------
    # CONTROL REMOTO (CELULAR)
    # ------------------------------------------

    def _remote_state(self) -> Dict[str, Any]:
        return {
            "model": self.model_manager.active_model or "",
            "busy": bool(self._busy),
            "pc": bool(self.pc_session.is_controlling),
        }

    def _remote_publish(self, event: Dict[str, Any]):
        if self.remote.running:
            try:
                self.remote.publish(event)
            except Exception:
                pass

    def _toggle_remote(self):
        if self.remote.running:
            self._stop_remote()
        else:
            self._start_remote()

    def _start_remote(self):
        try:
            port = self.remote.start()
        except Exception as exc:
            self._menu_remote_var.set(False)
            messagebox.showerror(
                "Control remoto",
                f"No se pudo iniciar el servidor remoto:\n{exc}",
                parent=self.root,
            )
            return

        self.remote_active = True
        self._menu_remote_var.set(True)
        self.remote_btn.config(text="⇄ Remoto: ON", fg=ACCENT_GREEN)
        if hasattr(self, "sidebar_remote_status"):
            self.sidebar_remote_status.config(text="⇄ Celular activo", fg=ACCENT_GREEN)
        self._set_status(f"⇄ Control remoto activo · puerto {port}", ACCENT_GREEN)
        try:
            self._show_remote_dialog()
        except Exception:
            pass
        self._notify(
            "Control remoto activo",
            f"Escanea el QR para conectar tu celular: {self._remote_url()}",
        )

    def _stop_remote(self):
        try:
            self.remote.stop()
        except Exception:
            pass
        self.remote_active = False
        self._menu_remote_var.set(False)
        self.remote_btn.config(text="⇄ Remoto: OFF", fg=FG_MUTED)
        if hasattr(self, "sidebar_remote_status"):
            self.sidebar_remote_status.config(text="⇄ Celular desconectado", fg=FG_MUTED)
        self._close_remote_dialog()
        self._set_status("Control remoto desactivado", FG_MUTED)

    def _remote_url(self) -> str:
        try:
            return self.remote.url()
        except Exception:
            return ""

    def _copy_remote_url(self):
        if not self.remote.running:
            self._set_status("Activa primero el control remoto", ACCENT_YELLOW)
            return
        url = self._remote_url()
        if not url:
            return
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self._set_status("Enlace remoto copiado al portapapeles", ACCENT_GREEN)
        except Exception:
            pass

    def _show_remote_qr(self):
        if not self.remote.running:
            self._start_remote()
            return
        try:
            self._show_remote_dialog()
        except Exception:
            pass

    def _close_remote_dialog(self):
        dialog = self._remote_dialog
        self._remote_dialog = None
        self._remote_clients_label = None
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except Exception:
                pass

    def _show_remote_dialog(self):
        if not self.remote.running:
            return
        self._close_remote_dialog()
        url = self._remote_url()

        dialog = tk.Toplevel(self.root)
        dialog.title("Control remoto · Ghost App")
        dialog.configure(bg=BG_PANEL)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.attributes("-topmost", True)
        dialog.protocol("WM_DELETE_WINDOW", self._close_remote_dialog)
        self._remote_dialog = dialog

        header = tk.Frame(dialog, bg=BG_PANEL, padx=18, pady=14)
        header.pack(fill="x")
        tk.Label(
            header, text="⇄ Control desde tu celular", bg=BG_PANEL, fg=ACCENT_CYAN,
            font=(FONT_UI, 13, "bold"),
        ).pack(anchor="w")
        tk.Label(
            header,
            text="Escanea el QR con la cámara del teléfono.\nDebes estar en la misma red Wi-Fi que este PC.",
            bg=BG_PANEL, fg=FG_MUTED, font=(FONT_UI, 9), justify="left",
        ).pack(anchor="w", pady=(4, 0))

        body = tk.Frame(dialog, bg=BG_PANEL, padx=18, pady=4)
        body.pack(fill="both", expand=True)

        qr_holder = tk.Frame(body, bg="#FFFFFF", padx=8, pady=8)
        qr_holder.pack(pady=(4, 10))

        qr_shown = False
        try:
            import qrcode

            qr = qrcode.QRCode(border=1, box_size=6)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="#0D1117", back_color="#FFFFFF").convert("RGB")
            img = img.resize((260, 260), Image.NEAREST)
            photo = ImageTk.PhotoImage(img)
            self._remote_qr_photo = photo
            tk.Label(qr_holder, image=photo, bg="#FFFFFF", bd=0).pack()
            qr_shown = True
        except Exception:
            qr_shown = False

        if not qr_shown:
            tk.Label(
                qr_holder, text="QR no disponible.\nUsa el enlace de abajo.",
                bg="#FFFFFF", fg="#0D1117", font=(FONT_UI, 10, "bold"),
                width=28, height=8,
            ).pack()

        link = tk.Entry(
            body, bg=BG_INPUT, fg=ACCENT_CYAN, font=(FONT_MONO, 9), relief="flat",
            justify="center", readonlybackground=BG_INPUT,
        )
        link.insert(0, url)
        link.config(state="readonly")
        link.pack(fill="x", ipady=7)

        self._remote_clients_label = tk.Label(
            body, text=f"⇄ {self.remote.client_count} dispositivo(s) conectado(s)",
            bg=BG_PANEL, fg=FG_MUTED, font=(FONT_UI, 9),
        )
        self._remote_clients_label.pack(anchor="w", pady=(8, 0))

        tk.Label(
            body,
            text="El enlace contiene una clave privada. No lo compartas fuera de tu red.",
            bg=BG_PANEL, fg=ACCENT_YELLOW, font=(FONT_UI, 8), justify="left", wraplength=300,
        ).pack(anchor="w", pady=(6, 0))

        actions = tk.Frame(body, bg=BG_PANEL, pady=14)
        actions.pack(fill="x")

        self._button(
            actions, "Copiar enlace", self._copy_remote_url,
            ACCENT_PURPLE, "#FFFFFF", "#C084FC", pad=(12, 6),
        ).pack(side="left")

        self._button(
            actions, "Detener control", self._stop_remote,
            ACCENT_RED, "#FFFFFF", "#FF7B72", pad=(12, 6),
        ).pack(side="right")

        dialog.update_idletasks()
        try:
            x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
            y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_height()) // 3)
            dialog.geometry(f"+{x}+{y}")
        except Exception:
            pass

        dialog.lift()
        dialog.focus_force()

    def _poll_remote(self):
        try:
            if self.remote.running:
                for action, payload in self.remote.drain_incoming():
                    try:
                        self._handle_remote_action(action, payload)
                    except Exception:
                        pass
                label = self._remote_clients_label
                if label is not None:
                    try:
                        if label.winfo_exists():
                            label.config(
                                text=f"⇄ {self.remote.client_count} dispositivo(s) conectado(s)"
                            )
                    except Exception:
                        pass
        finally:
            self.root.after(250, self._poll_remote)

    def _handle_remote_action(self, action: str, payload: Any):
        if action == "message":
            text = str(payload or "").strip()
            if not text:
                return
            if self._busy:
                self._remote_publish({
                    "type": "chat", "tag": "system",
                    "text": "Ghost está ocupado. Pulsa Detener o espera a que termine.",
                })
                return
            self._start_turn(text)
        elif action == "stop":
            self._emergency_stop()
        elif action == "new":
            if self._busy:
                self._remote_publish({
                    "type": "chat", "tag": "system",
                    "text": "Detén la respuesta actual antes de iniciar una conversación nueva.",
                })
                return
            self._new_conversation()

    def _toggle_scope(self):
        if self.scope.mode == "project":
            self.scope.set_scope("global")
            self.scope_btn.config(text="○ Global", fg=ACCENT_RED)
            if hasattr(self, "sidebar_project_btn"):
                self.sidebar_project_btn.config(text="○  Sin proyecto")
        else:
            folder = filedialog.askdirectory(
                initialdir=str(self.scope.project_root),
                title="Selecciona carpeta raíz del proyecto",
            )
            self.scope.set_scope("project", folder or str(self.scope.project_root))
            name = Path(self.scope.project_root).name or "No Project"
            self.scope_btn.config(text=f"◆ {name}", fg=ACCENT_YELLOW)
            if hasattr(self, "sidebar_project_btn"):
                self.sidebar_project_btn.config(text=f"◆  {name}")

    def _choose_project(self):
        folder = filedialog.askdirectory(
            initialdir=str(self.scope.project_root),
            title="Selecciona carpeta raíz del proyecto",
        )
        if not folder:
            return
        self.scope.set_scope("project", folder)
        name = Path(folder).name or "No Project"
        self.scope_btn.config(text=f"◆ {name}", fg=ACCENT_YELLOW)
        if hasattr(self, "sidebar_project_btn"):
            self.sidebar_project_btn.config(text=f"◆  {name}")
        self._set_status(f"Proyecto activo: {name}", ACCENT_YELLOW)

    def _update_model_label(self):
        m = self.model_manager.active_model or "Sin configurar"
        mode = "✦ " if self.model_manager.is_random_free_mode else ""
        text = f"{mode}{m}"
        if hasattr(self, "model_name_label"):
            self.model_name_label.config(
                text=m if m != "Sin configurar" else "Modelo: Sin configurar",
                fg=FG_TEXT if self.model_manager.active_model else FG_MUTED,
            )
        else:
            self.model_label.config(
                text=f"Modelo: {text}",
                fg=FG_TEXT if self.model_manager.active_model else FG_MUTED,
            )
        if hasattr(self, "gemini_model_btn"):
            self.gemini_model_btn.config(
                text=f"{text} ▾" if self.model_manager.active_model else "Automático ▾",
                fg=FG_TEXT if self.model_manager.active_model else FG_MUTED,
            )
        if not self._busy:
            self._idle_status()

    def _open_models_dialog(self):
        ModelConfigDialog(self.root, self.model_manager, self.worker, self._update_model_label)

    def _show_shortcuts(self):
        messagebox.showinfo(
            "Atajos de Ghost App",
            "Enter\t\tEnviar mensaje\n"
            "Shift+Enter\tSalto de línea\n"
            "Ctrl+Enter\tEnviar mensaje\n"
            "Ctrl+N\t\tNueva conversación\n"
            "Ctrl+L\t\tLimpiar pantalla\n"
            "Ctrl+R\t\tControl remoto (QR)\n"
            "Esc\t\tDetener control / respuesta\n"
            "Ctrl+Q\t\tSalir",
            parent=self.root,
        )

    def _show_about(self):
        messagebox.showinfo(
            "Acerca de Ghost App",
            "◈ Ghost App — AI PC Controller\n\n"
            "Agente autónomo de escritorio con control de archivos,\n"
            "terminal, mouse, teclado, ventanas y pantalla.\n\n"
            "Incluye streaming en vivo, voz (TTS) y notificaciones.\n"
            "Control remoto desde el celular por Wi-Fi con QR.\n"
            "Modelos locales y en la nube compatibles con OpenAI.",
            parent=self.root,
        )

    # ------------------------------------------
    # SESIÓN / PROCESOS
    # ------------------------------------------

    def _new_conversation(self):
        if self._busy:
            messagebox.showinfo(
                "Respuesta en curso",
                "Detén la respuesta actual antes de iniciar una nueva conversación.",
                parent=self.root,
            )
            return
        self._init_messages()
        self._clear_screen_content()
        self._active_chat_id = None
        self._empty = True
        self._update_empty_state()
        if hasattr(self, "chat_title_label"):
            self.chat_title_label.config(text="Nuevo chat")
        self.pc_session.stop_control()
        self.pc_session.reset_abort()
        self._drop_context_screenshots()
        self._remote_publish({"type": "clear"})
        self._hide_placeholder()
        self.input_text.delete("1.0", tk.END)
        self._show_placeholder()
        self._refresh_history()
        self._set_status("Nueva conversación", ACCENT_GREEN)

    def _clear_screen(self):
        self._clear_screen_content()
        self._empty = True
        self._update_empty_state()
        self._set_status("Pantalla limpia · contexto conservado", FG_MUTED)

    def _clear_screen_content(self):
        self.chat_box.config(state="normal")
        self.chat_box.delete("1.0", tk.END)
        self.chat_box.config(state="disabled")

    def _poll_processes(self):
        try:
            for event in self.registry.proc_manager.pop_completed_events():
                if event["code"] == 0:
                    self._append_success(
                        f"✔ Proceso [{event['id']}] '{event['command']}' completado correctamente.\n"
                    )
                    self._notify("Proceso completado", f"'{event['command'][:90]}' terminó correctamente.")
                else:
                    self._append_error(
                        f"✖ Proceso [{event['id']}] '{event['command']}' terminó con código {event['code']}.\n"
                    )
                    self._notify(
                        "Proceso finalizado con error",
                        f"'{event['command'][:90]}' terminó con código {event['code']}.",
                    )

            if not self._busy:
                active = self.registry.proc_manager.get_active_processes()
                if active:
                    self._set_status(
                        f"● {len(active)} proceso(s) en segundo plano en ejecución", ACCENT_YELLOW
                    )
                else:
                    self._idle_status()
        except Exception:
            pass
        self.root.after(1500, self._poll_processes)

    # ------------------------------------------
    # ENVÍO / TURNO DEL AGENTE
    # ------------------------------------------

    def _send_message(self):
        if self._busy:
            self._set_status("Espera a que Ghost termine o pulsa Detener.", ACCENT_YELLOW)
            return

        if self._placeholder_active:
            return

        text = self.input_text.get("1.0", "end-1c").strip()
        if not text:
            return

        if not self.model_manager.active_model:
            messagebox.showinfo("Sin modelo", "Primero configura un modelo en '◈ Modelos'.", parent=self.root)
            return

        self.input_text.delete("1.0", tk.END)
        self.input_text.config(height=2)
        self._start_turn(text)

    def _start_turn(self, text: str) -> bool:
        """Inicia un turno del agente. Se usa tanto desde el PC como desde el celular."""
        if self._busy:
            self._set_status("Espera a que Ghost termine o pulsa Detener.", ACCENT_YELLOW)
            return False

        if not self.model_manager.active_model:
            self._set_status("Sin modelo configurado: abre '◈ Modelos'.", ACCENT_RED)
            self._remote_publish({
                "type": "chat", "tag": "error",
                "text": "No hay ningún modelo configurado en el PC.",
            })
            return False

        self._ensure_active_chat(text)
        self._append_user(text)

        self._busy = True
        try:
            self.send_btn.config(text="…", fg=FG_MUTED)
        except Exception:
            pass
        self.pc_session.reset_abort()
        self.pc_session.last_screenshot_b64 = None
        self.voice.stop()

        self._last_assistant_text = ""
        self._stream_started = False
        self._stream_start_index = None
        self._stream_buffer = []

        self.messages.append({"role": "user", "content": text})
        self._trim_context()
        self._sync_active_chat()
        self._start_thinking()
        self._start_ui_poller()
        self._agent_future = self.worker.submit(self._agent_turn())
        return True

    async def _agent_turn(self):
        try:
            for _ in range(self.MAX_AGENT_TURNS):
                if self.pc_session.abort_requested:
                    self._ui(self._append_system, "\n■ Turno detenido por el usuario.\n")
                    break

                response_msg = await self.model_manager.generate_response(
                    messages=self.messages,
                    tools=self._current_schemas(),
                    on_token=self._enqueue_stream_token,
                    on_retry=self._on_model_retry,
                )

                if not response_msg:
                    self._ui_queue.put(("stream_end", None, False))
                    detail = getattr(self.model_manager, "last_error", "") or "Sin detalles del servidor."
                    retryable = bool(getattr(self.model_manager, "last_error_retryable", False))
                    hint = (
                        "Se agotaron los reintentos automáticos."
                        if retryable
                        else "Este error no parece recuperable automáticamente."
                    )
                    self._ui(self._append_error_report, detail, hint)
                    self._ui(
                        self._set_status,
                        "Error del modelo: revisa el detalle en el chat",
                        ACCENT_RED,
                    )
                    break

                self.messages.append(response_msg)

                content = response_msg.get("content")
                tool_calls = response_msg.get("tool_calls")
                self._ui_queue.put(("stream_end", content, not bool(tool_calls)))

                if not tool_calls:
                    break

                self._drop_context_screenshots()
                pc_action_done = False
                screenshot_taken = False

                for tool_call in tool_calls:
                    if self.pc_session.abort_requested:
                        break

                    func_name = tool_call["function"]["name"]
                    raw_args = tool_call["function"]["arguments"]
                    if isinstance(raw_args, str):
                        try:
                            args = json.loads(raw_args)
                        except Exception:
                            args = {}
                    else:
                        args = raw_args if isinstance(raw_args, dict) else {}

                    self._ui(self._append_tool_call, func_name, args)

                    if func_name.startswith("pc_") and func_name not in ("pc_screenshot", "pc_window_list"):
                        pc_action_done = True
                    if func_name == "pc_screenshot":
                        screenshot_taken = True

                    if self._confirm_required(func_name):
                        approved = await self._ask_gui_confirm(
                            f"¿Permitir que Ghost AI ejecute '{func_name}'?\n{args}"
                        )
                        if not approved:
                            tool_result = "CANCELADO: El usuario denegó la acción."
                        else:
                            old_policy = self.registry.review_policy
                            self.registry.review_policy = "auto"
                            tool_result = await self.registry.execute_tool(func_name, args)
                            self.registry.review_policy = old_policy
                    else:
                        tool_result = await self.registry.execute_tool(func_name, args)

                    self._ui(self._append_tool_result, tool_result)

                    self.messages.append({
                        "role": "tool",
                        "tool_call_id": tool_call["id"],
                        "name": func_name,
                        "content": str(tool_result),
                    })

                if self.pc_session.abort_requested:
                    break

                # Adjuntar captura de pantalla al modelo (solo se conserva la última).
                if self.pc_session.last_screenshot_b64:
                    b64 = self.pc_session.last_screenshot_b64
                    self.pc_session.last_screenshot_b64 = None
                    self._attach_screenshot(b64)
                    self._ui(self._append_system, "◎ Captura de pantalla enviada al modelo.\n")
                elif self.auto_verify_enabled and pc_action_done and not screenshot_taken:
                    await self.registry.execute_tool("pc_screenshot", {})
                    if self.pc_session.last_screenshot_b64:
                        b64 = self.pc_session.last_screenshot_b64
                        self.pc_session.last_screenshot_b64 = None
                        self._attach_screenshot(b64)
                        self._ui(self._append_system, "◉ Verificación visual automática realizada.\n")
            else:
                self._ui(
                    self._append_system,
                    "\n! Se alcanzó el límite de turnos del agente. Pide una nueva instrucción para continuar.\n",
                )
        except Exception as e:
            self._ui_queue.put(("stream_end", None, False))
            self._ui(self._append_error, f"\n✖ Error en el agente: {e}\n")
        finally:
            self.pc_session.stop_control()
            self._ui_queue.put(("stream_end", None, False))
            self._ui(self._finish_turn_ui)

    async def _ask_gui_confirm(self, message: str) -> bool:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        remote_cid = None
        remote_fut = None

        if self.remote.running and self.remote.client_count > 0:
            try:
                remote_cid, remote_fut = self.remote.request_confirmation(message, loop)
            except Exception:
                remote_cid = None
                remote_fut = None

        if remote_fut is not None:
            def _relay(rf: asyncio.Future):
                if fut.done():
                    return
                try:
                    approved = rf.result()
                except Exception:
                    return
                self._ui(self._deliver_remote_confirm, fut, approved)

            remote_fut.add_done_callback(_relay)

        self._ui(self._show_confirm_dialog, message, fut, remote_cid)
        try:
            return bool(await fut)
        finally:
            if remote_cid:
                self.remote.cancel_confirmation(remote_cid)
                self.remote.publish({"type": "confirm_cancel", "id": remote_cid})

    def _deliver_remote_confirm(self, fut: asyncio.Future, approved: bool):
        self._close_confirm_dialog()
        if not fut.done():
            fut.get_loop().call_soon_threadsafe(fut.set_result, bool(approved))

    def _show_confirm_dialog(self, message: str, fut: asyncio.Future, remote_cid: Optional[str] = None):
        self._close_confirm_dialog()
        try:
            dialog = tk.Toplevel(self.root)
            dialog.title("Confirmación de Ghost AI")
            dialog.configure(bg=BG_PANEL)
            dialog.resizable(False, False)
            dialog.transient(self.root)
            dialog.attributes("-topmost", True)
            dialog.protocol("WM_DELETE_WINDOW", lambda: self._resolve_confirm(fut, False))
            self._confirm_dialog = dialog
            self._confirm_future = fut

            header = tk.Frame(dialog, bg=BG_PANEL, padx=18, pady=14)
            header.pack(fill="x")
            tk.Label(
                header, text="! Ghost necesita tu permiso", bg=BG_PANEL, fg=ACCENT_YELLOW,
                font=(FONT_UI, 12, "bold"),
            ).pack(anchor="w")
            tk.Label(
                header, text=message, bg=BG_PANEL, fg=FG_TEXT, font=(FONT_UI, 9),
                justify="left", wraplength=420,
            ).pack(anchor="w", pady=(8, 0))

            if remote_cid:
                tk.Label(
                    header, text="⇄ También puedes responder desde tu celular.",
                    bg=BG_PANEL, fg=ACCENT_CYAN, font=(FONT_UI, 8),
                ).pack(anchor="w", pady=(8, 0))

            actions = tk.Frame(dialog, bg=BG_PANEL, padx=18, pady=14)
            actions.pack(fill="x")
            self._button(
                actions, "Permitir", lambda: self._resolve_confirm(fut, True),
                ACCENT_GREEN, "#FFFFFF", "#3FB950", pad=(14, 6),
            ).pack(side="right")
            self._button(
                actions, "Denegar", lambda: self._resolve_confirm(fut, False),
                BG_INPUT, ACCENT_RED, BG_HOVER, pad=(14, 6),
            ).pack(side="right", padx=(0, 8))

            dialog.bind("<Escape>", lambda _e: self._resolve_confirm(fut, False))
            dialog.bind("<Return>", lambda _e: self._resolve_confirm(fut, True))

            dialog.update_idletasks()
            try:
                x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - dialog.winfo_width()) // 2)
                y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - dialog.winfo_height()) // 3)
                dialog.geometry(f"+{x}+{y}")
            except Exception:
                pass
            dialog.lift()
            dialog.focus_force()
            try:
                dialog.grab_set()
            except Exception:
                pass
        except Exception:
            self._close_confirm_dialog()
            if not fut.done():
                fut.get_loop().call_soon_threadsafe(fut.set_result, False)

    def _resolve_confirm(self, fut: asyncio.Future, approved: bool):
        self._close_confirm_dialog()
        if not fut.done():
            fut.get_loop().call_soon_threadsafe(fut.set_result, bool(approved))

    def _close_confirm_dialog(self):
        dialog = self._confirm_dialog
        self._confirm_dialog = None
        self._confirm_future = None
        if dialog is not None:
            try:
                if dialog.winfo_exists():
                    try:
                        dialog.grab_release()
                    except Exception:
                        pass
                    dialog.destroy()
            except Exception:
                pass

    def _finish_turn_ui(self):
        self._busy = False
        self._agent_future = None
        self._stop_thinking()
        try:
            self.send_btn.config(text="→", fg="#52B788")
        except Exception:
            pass
        self._sync_active_chat()
        self._on_pc_control_state(self.pc_session.is_controlling)
        self._notify_turn_finished()

    def _notify_turn_finished(self):
        if not self.notifications_enabled:
            return
        if self.pc_session.abort_requested:
            return
        try:
            if self.root.focus_displayof() is not None:
                return
        except Exception:
            return
        summary = " ".join((self._last_assistant_text or "").split())
        if not summary:
            summary = "La tarea terminó. Abre Ghost App para ver el resultado."
        if len(summary) > 140:
            summary = summary[:137] + "…"
        self._notify("Ghost AI terminó", summary)

    # ------------------------------------------
    # CONTEXTO / CAPTURAS
    # ------------------------------------------

    @staticmethod
    def _is_screenshot_message(message: Dict[str, Any]) -> bool:
        content = message.get("content")
        return isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        )

    def _drop_context_screenshots(self):
        self.messages = [m for m in self.messages if not self._is_screenshot_message(m)]

    def _attach_screenshot(self, b64: str):
        self._drop_context_screenshots()
        self.messages.append({
            "role": "user",
            "content": [
                {"type": "text", "text": "Captura de pantalla actual del escritorio:"},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
            ],
        })

    def _trim_context(self):
        if len(self.messages) <= self.MAX_CONTEXT_MESSAGES:
            return
        cut = len(self.messages) - self.MAX_CONTEXT_MESSAGES
        while cut < len(self.messages):
            msg = self.messages[cut]
            if msg.get("role") == "user" and not self._is_screenshot_message(msg):
                break
            cut += 1
        if cut < len(self.messages):
            self.messages = [self.messages[0]] + self.messages[cut:]

    # ------------------------------------------
    # CONTROL DE PC / ESTADO
    # ------------------------------------------

    def _on_pc_control_state(self, active: bool):
        if active:
            self.pc_badge.config(text="● CONTROLANDO PC", bg="#083344", fg=ACCENT_CYAN)
        else:
            self.pc_badge.config(text="● PC INACTIVO", bg=BG_INPUT, fg=FG_MUTED)

    def _emergency_stop(self):
        was_active = self.pc_session.is_controlling or self._busy
        self.pc_session.emergency_abort()
        self.voice.stop()

        # Cancela cualquier confirmación pendiente (local o remota).
        pending = self._confirm_future
        if pending is not None and not pending.done():
            self._resolve_confirm(pending, False)

        if self._agent_future is not None and not self._agent_future.done():
            try:
                self._agent_future.cancel()
            except Exception:
                pass
        if was_active:
            self._append_error("\n■ Acción detenida por el usuario.\n")
            self._set_status("Detenido por el usuario", ACCENT_RED)

    # ------------------------------------------
    # CIERRE
    # ------------------------------------------

    def _on_close(self):
        self.pc_session.emergency_abort()
        try:
            self.remote.stop()
        except Exception:
            pass
        try:
            self.voice.stop()
            self.voice.shutdown()
        except Exception:
            pass
        self._close_remote_dialog()
        self._close_confirm_dialog()
        self._close_toast()
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass

        async def _shutdown():
            try:
                await self.registry.proc_manager.kill_all()
            finally:
                self.worker.stop()

        try:
            self.worker.submit(_shutdown())
        except Exception:
            pass

        self.root.after(250, self.root.destroy)


if __name__ == "__main__":
    root = tk.Tk()
    app = GhostDesktopApp(root)
    root.mainloop()
