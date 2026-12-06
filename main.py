import asyncio
import copy
import json
import os
import random
import sys
import time
import httpx
from pathlib import Path
from dataclasses import dataclass, field
from typing import Dict, List, Any, Callable, Optional
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import Prompt, Confirm

from prompt_toolkit import PromptSession
from InquirerPy import inquirer

# Evita errores de codificación (cp1252) con emojis en consolas de Windows.
if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

console = Console()
_session: Optional[PromptSession] = None

def get_session() -> Optional[PromptSession]:
    global _session
    if _session is None:
        try:
            _session = PromptSession()
        except Exception:
            _session = None
    return _session

async def pt_prompt(message: str, is_password: bool = False) -> str:
    sess = get_session()
    if sess:
        try:
            return await sess.prompt_async(message, is_password=is_password)
        except Exception:
            pass
    return Prompt.ask(message, password=is_password)


# ==========================================
# 1. GESTOR DE MODELOS Y API KEYS
# ==========================================

@dataclass
class ModelEndpoint:
    name: str
    provider_type: str  # "local" o "api"
    base_url: str
    api_key: Optional[str] = None
    available_models: List[str] = field(default_factory=list)

class ModelManager:
    CONFIG_PATH = Path.home() / ".ghost_cli" / "config.json"

    def __init__(self):
        self.endpoints: Dict[str, ModelEndpoint] = {}
        self.active_model: Optional[str] = None
        self.active_endpoint: Optional[ModelEndpoint] = None
        self.is_random_free_mode: bool = False
        # Diagnóstico del último fallo del modelo (para mostrarlo en la App/CLI)
        self.last_error: str = ""
        self.last_error_status: int = 0
        self.last_error_retryable: bool = False
        self.load_config()

    def save_config(self):
        """Guarda endpoints, API keys y modelo activo en el dispositivo."""
        try:
            self.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "active_endpoint": self.active_endpoint.name if self.active_endpoint else None,
                "active_model": self.active_model,
                "is_random_free_mode": self.is_random_free_mode,
                "endpoints": {
                    name: {
                        "name": ep.name,
                        "provider_type": ep.provider_type,
                        "base_url": ep.base_url,
                        "api_key": ep.api_key,
                        "available_models": ep.available_models,
                    }
                    for name, ep in self.endpoints.items()
                },
            }
            self.CONFIG_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def load_config(self):
        """Carga endpoints, API keys y modelo activo guardados en el dispositivo."""
        if not self.CONFIG_PATH.exists():
            return
        try:
            data = json.loads(self.CONFIG_PATH.read_text(encoding="utf-8"))
            endpoints_raw = data.get("endpoints", {})
            for name, ep_data in endpoints_raw.items():
                self.endpoints[name] = ModelEndpoint(
                    name=ep_data["name"],
                    provider_type=ep_data["provider_type"],
                    base_url=ep_data["base_url"],
                    api_key=ep_data.get("api_key"),
                    available_models=ep_data.get("available_models", []),
                )
            active_ep_name = data.get("active_endpoint")
            if active_ep_name and active_ep_name in self.endpoints:
                self.active_endpoint = self.endpoints[active_ep_name]
            self.active_model = data.get("active_model")
            self.is_random_free_mode = bool(data.get("is_random_free_mode", False))
        except Exception:
            pass

    async def add_local_endpoint(self, name: str, base_url: str) -> bool:
        console.print(f"[bold cyan]🔍 Conectando a endpoint local:[/] {base_url}")
        models = await self._fetch_models(base_url)
        
        if models:
            endpoint = ModelEndpoint(
                name=name, provider_type="local", base_url=base_url, available_models=models
            )
            self.endpoints[name] = endpoint
            if not self.active_model:
                self.active_endpoint = endpoint
                self.active_model = models[0]
            self.save_config()
            console.print(f"[bold green]✔ Agregado — {len(models)} modelo(s) encontrado(s)[/bold green]")
            return True
        else:
            console.print(f"[bold red]❌ No se pudo obtener modelos de {base_url}[/bold red]")
            return False

    async def add_api_endpoint(self, provider: str, api_key: str, base_url: Optional[str] = None) -> bool:
        default_urls = {
            "unorouter": "https://api.unorouter.com/v1",
            "openrouter": "https://openrouter.ai/api/v1",
            "google": "https://generativelanguage.googleapis.com/v1beta/openai",
            "openai": "https://api.openai.com/v1",
            "deepseek": "https://api.deepseek.com/v1"
        }
        target_url = base_url or default_urls.get(provider.lower(), "https://api.unorouter.com/v1")
        console.print(f"[bold cyan]🔑 Verificando API Key para {provider}...[/]")
        
        models = await self._fetch_models(target_url, api_key)
        
        if models:
            endpoint = ModelEndpoint(
                name=provider, provider_type="api", base_url=target_url, api_key=api_key, available_models=models
            )
            self.endpoints[provider] = endpoint
            if not self.active_model:
                self.active_endpoint = endpoint
                self.active_model = models[0]
            self.save_config()
            console.print(f"[bold green]✔ Agregado — {len(models)} modelo(s) encontrado(s)[/bold green]")
            return True
        else:
            console.print(f"[bold red]❌ Error de autenticación o endpoint no válido para {provider}[/bold red]")
            return False

    async def _fetch_models(self, base_url: str, api_key: Optional[str] = None) -> Optional[List[str]]:
        url = f"{base_url.rstrip('/')}/models"
        headers = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                res = await client.get(url, headers=headers)
                if res.status_code == 200:
                    data = res.json()
                    if isinstance(data, dict) and "data" in data and isinstance(data["data"], list):
                        extracted_models = [m["id"] for m in data["data"] if isinstance(m, dict) and "id" in m]
                        if extracted_models:
                            return extracted_models
                    elif isinstance(data, list):
                        return [m["id"] for m in data if isinstance(m, dict) and "id" in m]
                    return ["default-model"]
                return None
        except Exception:
            return ["default-model"]

    def _get_free_models(self, endpoint: ModelEndpoint) -> List[str]:
        return [m for m in endpoint.available_models if "free" in m.lower()]

    # ------------------------------------------
    # DIAGNÓSTICO Y REINTENTOS DEL MODELO
    # ------------------------------------------

    @staticmethod
    def _response_has_payload(message: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(message, dict):
            return False
        content = message.get("content")
        if isinstance(content, str) and content.strip():
            return True
        return bool(message.get("tool_calls"))

    # ------------------------------------------
    # THOUGHT SIGNATURES (Gemini 3/4)
    # ------------------------------------------

    GOOGLE_DUMMY_SIGNATURE = "skip_thought_signature_validator"

    @staticmethod
    def _is_google_endpoint(endpoint: Optional[ModelEndpoint]) -> bool:
        url = (endpoint.base_url if endpoint else "") or ""
        return (
            "generativelanguage.googleapis.com" in url
            or "aiplatform.googleapis.com" in url
        )

    @staticmethod
    def _has_thought_signature(tool_call: Dict[str, Any]) -> bool:
        extra = tool_call.get("extra_content")
        if isinstance(extra, dict):
            google = extra.get("google")
            if isinstance(google, dict) and google.get("thought_signature"):
                return True
        # Algunos proxies exponen la firma directamente.
        return bool(tool_call.get("thought_signature"))

    @staticmethod
    def _merge_streamed_text(current: str, incoming: str) -> str:
        """Une fragmentos de streaming sin duplicar texto ya recibido completo."""
        if not incoming:
            return current
        if not current:
            return incoming
        if incoming == current or current.endswith(incoming):
            return current
        if incoming.startswith(current):
            return incoming
        return current + incoming

    @staticmethod
    def _tool_call_name(tool_call: Dict[str, Any]) -> str:
        fn = tool_call.get("function")
        if isinstance(fn, dict):
            return str(fn.get("name") or "")
        return ""

    def _prepare_messages_for_provider(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """Sanea el historial para Gemini 3/4.

        - Asegura las thought_signatures que exige al usar tools.
        - Descarta functionCalls desconocidos o sin respuesta (por ejemplo,
          si el usuario detuvo el turno a mitad de las herramientas).
        """
        if not self._is_google_endpoint(self.active_endpoint):
            return messages

        allowed_names = set()
        for tool in tools or []:
            if isinstance(tool, dict):
                fn = tool.get("function")
                if isinstance(fn, dict) and fn.get("name"):
                    allowed_names.add(str(fn["name"]))

        result_ids = {
            m.get("tool_call_id")
            for m in messages
            if isinstance(m, dict)
            and m.get("role") == "tool"
            and m.get("tool_call_id")
        }

        prepared: List[Dict[str, Any]] = []
        for msg in messages:
            if not (
                isinstance(msg, dict)
                and msg.get("role") == "assistant"
                and isinstance(msg.get("tool_calls"), list)
                and msg["tool_calls"]
            ):
                prepared.append(msg)
                continue

            kept = []
            for call in msg["tool_calls"]:
                if not isinstance(call, dict):
                    continue
                call_id = call.get("id")
                name = self._tool_call_name(call)
                if allowed_names and name not in allowed_names:
                    continue
                if call_id and call_id not in result_ids:
                    continue
                kept.append(call)

            if len(kept) != len(msg["tool_calls"]):
                msg = copy.deepcopy(msg)
                if kept:
                    msg["tool_calls"] = kept
                else:
                    msg.pop("tool_calls", None)
                    content = msg.get("content")
                    if not (isinstance(content, str) and content.strip()):
                        continue

            if msg.get("tool_calls"):
                first = msg["tool_calls"][0]
                if isinstance(first, dict) and not self._has_thought_signature(first):
                    msg = copy.deepcopy(msg)
                    first = msg["tool_calls"][0]
                    extra = first.get("extra_content")
                    if not isinstance(extra, dict):
                        extra = {}
                        first["extra_content"] = extra
                    google = extra.get("google")
                    if not isinstance(google, dict):
                        google = {}
                        extra["google"] = google
                    google["thought_signature"] = self.GOOGLE_DUMMY_SIGNATURE

            prepared.append(msg)

        # Elimina resultados de herramientas huérfanos: Gemini rechaza un
        # functionResponse sin su functionCall correspondiente.
        kept_ids = set()
        for msg in prepared:
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                for call in msg.get("tool_calls") or []:
                    if isinstance(call, dict) and call.get("id"):
                        kept_ids.add(call["id"])
        prepared = [
            m for m in prepared
            if not (
                isinstance(m, dict)
                and m.get("role") == "tool"
                and m.get("tool_call_id")
                and m["tool_call_id"] not in kept_ids
            )
        ]
        return prepared

    @staticmethod
    def _is_retryable_status(status: int) -> bool:
        return status in (0, 408, 409, 425, 429, 500, 502, 503, 504, 524, 529)

    @staticmethod
    def _is_retryable_exception(exc: Exception) -> bool:
        name = type(exc).__name__.lower()
        text = str(exc).lower()
        transient = (
            "timeout", "connect", "network", "readerror", "remoteprotocol",
            "temporarily", "try again", "reset", "unreachable", "eof",
        )
        return any(token in name or token in text for token in transient)

    @staticmethod
    def _shorten_error(text: str, limit: int = 300) -> str:
        clean = " ".join(str(text or "").split())
        if not clean:
            return "sin detalles del servidor"
        return clean if len(clean) <= limit else clean[: limit - 1] + "…"

    def _set_last_error(self, status: int, text: str, retryable: bool):
        self.last_error_status = int(status or 0)
        self.last_error_retryable = bool(retryable)
        prefix = f"HTTP {status}: " if status else ""
        self.last_error = prefix + self._shorten_error(text)

    def _clear_last_error(self):
        self.last_error = ""
        self.last_error_status = 0
        self.last_error_retryable = False

    async def select_active_model_interactively(self):
        choices = []
        mapping = {}

        for ep_name, ep in self.endpoints.items():
            free_models = self._get_free_models(ep)
            if free_models:
                special_label = f"🎲 [RANDOM FREE] {ep_name} ({len(free_models)} modelos disponibles)"
                choices.append(special_label)
                mapping[special_label] = (ep, "random_free")

        for ep_name, ep in self.endpoints.items():
            for m in ep.available_models:
                label = f"[{ep.provider_type.upper()}] {ep_name} -> {m}"
                choices.append(label)
                mapping[label] = (ep, m)

        if not choices:
            console.print("[yellow]⚠️ Primero debes agregar un endpoint o una API Key.[/yellow]")
            return

        selected_label = await inquirer.fuzzy(
            message="Escribe para buscar un modelo (Fuzzy Search):",
            choices=choices,
            default=choices[0]
        ).execute_async()

        selected_ep, selected_model = mapping[selected_label]
        self.active_endpoint = selected_ep

        if selected_model == "random_free":
            self.is_random_free_mode = True
            free_list = self._get_free_models(selected_ep)
            self.active_model = random.choice(free_list)
            console.print(f"[bold green]✔ Modo Random Free activado sobre {selected_ep.name}![/bold green]")
            console.print(f"[cyan]🎲 Primer modelo seleccionado al azar:[/] [bold yellow]{self.active_model}[/bold yellow]")
        else:
            self.is_random_free_mode = False
            self.active_model = selected_model
            console.print(f"[bold green]✔ Modelo activo cambiado a:[/] [cyan]{self.active_model}[/cyan]")
        self.save_config()

    MAX_REQUEST_RETRIES = 3

    async def generate_response(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        on_token: Optional[Callable[[str], None]] = None,
        on_retry: Optional[Callable[[int, int, str, float], None]] = None,
    ) -> Optional[Dict[str, Any]]:
        self._clear_last_error()
        if not self.active_endpoint or not self.active_model:
            self._set_last_error(
                0, "No hay un modelo o endpoint activo seleccionado.", False
            )
            console.print("[bold red]❌ No hay un modelo o endpoint activo seleccionado.[/bold red]")
            return None

        url = f"{self.active_endpoint.base_url.rstrip('/')}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self.active_endpoint.api_key:
            headers["Authorization"] = f"Bearer {self.active_endpoint.api_key}"

        if "openrouter" in self.active_endpoint.base_url or "unorouter" in self.active_endpoint.base_url:
            headers["HTTP-Referer"] = "https://github.com/Ghost-CLI"
            headers["X-Title"] = "Ghost CLI Workspace"

        request_messages = self._prepare_messages_for_provider(messages, tools)

        free_candidates = self._get_free_models(self.active_endpoint) if self.is_random_free_mode else [self.active_model]
        tried_models = set()

        if not free_candidates:
            self._set_last_error(
                0, "No hay modelos gratuitos disponibles en este endpoint.", False
            )
            console.print("[bold red]❌ No hay modelos gratuitos disponibles en este endpoint.[/bold red]")
            return None

        while free_candidates:
            if self.is_random_free_mode:
                untried = [m for m in free_candidates if m not in tried_models]
                if not untried:
                    message = "Todos los modelos gratuitos disponibles fallaron."
                    if self.last_error:
                        message += f" Último error: {self.last_error}"
                    self._set_last_error(
                        self.last_error_status,
                        message,
                        self.last_error_retryable,
                    )
                    console.print(f"[bold red]❌ {message}[/bold red]")
                    return None
                self.active_model = random.choice(untried)

            tried_models.add(self.active_model)

            payload: Dict[str, Any] = {
                "model": self.active_model,
                "messages": request_messages,
                "temperature": 0.7
            }
            if tools:
                payload["tools"] = tools

            emitted = False

            def _emit(chunk: str):
                nonlocal emitted
                emitted = True
                if on_token:
                    on_token(chunk)

            for attempt in range(1, self.MAX_REQUEST_RETRIES + 1):
                emitted = False
                status = 0
                error_text = ""
                try:
                    message, status, error_text = await self._request_completion(
                        url, headers, payload, _emit if on_token else None
                    )

                    if self._response_has_payload(message):
                        self._clear_last_error()
                        return message

                    if message is not None:
                        status = status or 200
                        error_text = "El modelo respondió sin contenido (respuesta vacía)"
                        retryable = True
                    else:
                        # Un 200 sin mensaje válido también es reintentable:
                        # suele indicar un cuerpo vacío o malformado.
                        retryable = self._is_retryable_status(status) or status == 200

                    # Si ya se mostraron tokens, no repetimos la petición para
                    # no duplicar texto en la interfaz.
                    if emitted:
                        self._set_last_error(
                            status,
                            f"{error_text} (la conexión se cortó durante el streaming)",
                            False,
                        )
                        console.print(
                            f"[bold red]❌ La conexión falló durante el streaming "
                            f"({status}):[/bold red] {self._shorten_error(error_text)}"
                        )
                        return None

                    if retryable and attempt < self.MAX_REQUEST_RETRIES:
                        delay = min(2 ** (attempt - 1), 5)
                        short_error = self._shorten_error(error_text, 160)
                        if on_retry:
                            on_retry(attempt + 1, self.MAX_REQUEST_RETRIES, short_error, delay)
                        console.print(
                            f"[yellow]⚠️ Error del modelo '{self.active_model}': "
                            f"{short_error}. "
                            f"Reintento {attempt + 1}/{self.MAX_REQUEST_RETRIES} en {delay}s…[/yellow]"
                        )
                        await asyncio.sleep(delay)
                        continue

                    self._set_last_error(status, error_text, retryable)
                    console.print(
                        f"[bold red]❌ Error de la API ({status}):[/bold red] "
                        f"{self._shorten_error(error_text)}"
                    )
                    if self.is_random_free_mode and len(tried_models) < len(free_candidates):
                        break
                    return None

                except Exception as e:
                    status = 0
                    error_text = f"{type(e).__name__}: {e}"
                    retryable = self._is_retryable_exception(e)

                    if emitted:
                        self._set_last_error(
                            0, f"{error_text} (durante el streaming)", False
                        )
                        console.print(
                            f"[bold red]❌ Error durante el streaming:[/bold red] "
                            f"{self._shorten_error(error_text)}"
                        )
                        return None

                    if retryable and attempt < self.MAX_REQUEST_RETRIES:
                        delay = min(2 ** (attempt - 1), 5)
                        short_error = self._shorten_error(error_text, 160)
                        if on_retry:
                            on_retry(attempt + 1, self.MAX_REQUEST_RETRIES, short_error, delay)
                        console.print(
                            f"[yellow]⚠️ Error de conexión con '{self.active_model}': "
                            f"{short_error}. "
                            f"Reintento {attempt + 1}/{self.MAX_REQUEST_RETRIES} en {delay}s…[/yellow]"
                        )
                        await asyncio.sleep(delay)
                        continue

                    self._set_last_error(0, error_text, retryable)
                    console.print(
                        f"[bold red]❌ Error al conectar con el modelo:[/bold red] "
                        f"{self._shorten_error(error_text)}"
                    )
                    if self.is_random_free_mode and len(tried_models) < len(free_candidates):
                        break
                    return None

            if self.is_random_free_mode and len(tried_models) < len(free_candidates):
                console.print(
                    f"[yellow]⚠️ El modelo gratis '{self.active_model}' falló. "
                    "Probando otro modelo gratis…[/yellow]"
                )
                await asyncio.sleep(1)
                continue
            return None

        return None

    async def _request_completion(
        self,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        on_token: Optional[Callable[[str], None]] = None,
    ) -> tuple[Optional[Dict[str, Any]], int, str]:
        """Realiza una petición (streaming si hay on_token) y devuelve (mensaje, status, error)."""
        if on_token:
            stream_payload = dict(payload)
            stream_payload["stream"] = True
            message, status, error_text = await self._stream_completion(
                url, headers, stream_payload, on_token
            )
            if message is not None:
                return message, status, ""
            # Algunos servidores no soportan streaming: reintentar en modo JSON.
            if status not in (400, 404, 405, 415, 422, 501):
                return None, status, error_text

        async with httpx.AsyncClient(timeout=120.0) as client:
            res = await client.post(url, json=payload, headers=headers)
            if res.status_code == 200:
                try:
                    data = res.json()
                except Exception:
                    return None, 200, f"Respuesta no JSON: {res.text[:300]}"
                choices = data.get("choices") or []
                if not choices:
                    return None, 200, f"Respuesta sin 'choices': {res.text[:300]}"
                message = choices[0].get("message")
                if not isinstance(message, dict):
                    return None, 200, f"Respuesta sin 'message': {res.text[:300]}"
                if on_token and message.get("content"):
                    on_token(message["content"])
                return message, 200, ""
            return None, res.status_code, res.text

    async def _stream_completion(
        self,
        url: str,
        headers: Dict[str, str],
        payload: Dict[str, Any],
        on_token: Callable[[str], None],
    ) -> tuple[Optional[Dict[str, Any]], int, str]:
        """Consume una respuesta SSE acumulando texto y tool_calls."""
        content_parts: List[str] = []
        tool_calls_acc: Dict[int, Dict[str, Any]] = {}
        id_to_index: Dict[str, int] = {}
        next_index = [0]
        message_extra: Dict[str, Any] = {}
        stream_error: Optional[str] = None
        stream_error_status = 0

        def _merge_extra(target: Dict[str, Any], source: Dict[str, Any]):
            for key, value in source.items():
                if isinstance(value, dict) and isinstance(target.get(key), dict):
                    _merge_extra(target[key], value)
                else:
                    target[key] = copy.deepcopy(value)

        def _capture_extra(source: Dict[str, Any]):
            extra = source.get("extra_content")
            if isinstance(extra, dict):
                existing = message_extra.setdefault("extra_content", {})
                _merge_extra(existing, extra)

        def _consume_line(raw_line: str) -> bool:
            nonlocal stream_error, stream_error_status
            line = raw_line.strip()
            if not line.startswith("data:"):
                return False
            data_str = line[5:].strip()
            if not data_str:
                return False
            if data_str == "[DONE]":
                return True
            try:
                chunk = json.loads(data_str)
            except Exception:
                return False

            # Algunos proveedores mandan el error dentro del stream con HTTP 200.
            err = chunk.get("error")
            if err:
                if isinstance(err, dict):
                    stream_error_status = int(err.get("code") or 0)
                    stream_error = str(
                        err.get("message") or err.get("type") or err
                    )
                else:
                    stream_error = str(err)
                return True

            choices = chunk.get("choices") or []
            if not choices:
                return False

            delta = choices[0].get("delta") or {}
            _capture_extra(chunk)
            _capture_extra(delta)
            text = delta.get("content")
            if text:
                content_parts.append(text)
                on_token(text)

            for tc in delta.get("tool_calls") or []:
                fn = tc.get("function") or {}
                tc_id = str(tc.get("id") or "")
                raw_index = tc.get("index")

                idx: Optional[int] = None
                if raw_index is not None:
                    try:
                        idx = int(raw_index)
                    except (TypeError, ValueError):
                        idx = None

                if idx is None:
                    if tc_id and tc_id in id_to_index:
                        idx = id_to_index[tc_id]
                    elif tc_id:
                        idx = next_index[0]
                        next_index[0] += 1
                        id_to_index[tc_id] = idx
                    elif tool_calls_acc:
                        # Fragmento de continuación sin index ni id.
                        idx = max(tool_calls_acc)
                    else:
                        idx = next_index[0]
                        next_index[0] += 1
                else:
                    next_index[0] = max(next_index[0], idx + 1)
                    if tc_id:
                        mapped = id_to_index.get(tc_id)
                        if mapped is not None and mapped != idx:
                            idx = mapped
                        else:
                            existing = tool_calls_acc.get(idx)
                            if (
                                isinstance(existing, dict)
                                and existing.get("id")
                                and existing["id"] != tc_id
                            ):
                                # Gemini puede repetir index en llamadas paralelas.
                                idx = next_index[0]
                                next_index[0] += 1
                            id_to_index[tc_id] = idx

                acc = tool_calls_acc.setdefault(
                    idx,
                    {
                        "id": "",
                        "type": "function",
                        "function": {"name": "", "arguments": ""},
                    },
                )
                if tc_id:
                    acc["id"] = tc_id
                if fn.get("name"):
                    acc["function"]["name"] = self._merge_streamed_text(
                        acc["function"]["name"], str(fn["name"])
                    )
                args = fn.get("arguments")
                if args:
                    if not isinstance(args, str):
                        args = json.dumps(args, ensure_ascii=False)
                    acc["function"]["arguments"] = self._merge_streamed_text(
                        acc["function"]["arguments"], args
                    )
                # Preservar metadatos del proveedor, especialmente
                # extra_content.google.thought_signature de Gemini 3/4.
                for key, value in tc.items():
                    if key in ("index", "id", "type", "function"):
                        continue
                    if isinstance(value, dict):
                        existing = acc.get(key)
                        if isinstance(existing, dict):
                            _merge_extra(existing, value)
                        else:
                            acc[key] = copy.deepcopy(value)
                    elif value is not None:
                        acc[key] = value
                for key, value in fn.items():
                    if key not in ("name", "arguments") and value is not None:
                        acc["function"][key] = value
            return False

        async with httpx.AsyncClient(timeout=120.0) as client:
            async with client.stream("POST", url, json=payload, headers=headers) as res:
                if res.status_code != 200:
                    body = await res.aread()
                    return None, res.status_code, body.decode("utf-8", errors="replace")

                content_type = res.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    body = await res.aread()
                    body_text = body.decode("utf-8", errors="replace")

                    if body_text.lstrip().startswith("data:"):
                        # SSE sin Content-Type correcto: procesarlo como eventos.
                        for line in body_text.splitlines():
                            if _consume_line(line):
                                break
                    else:
                        # Proveedor que ignora stream=True y responde JSON normal.
                        try:
                            data = json.loads(body_text)
                            message = data["choices"][0]["message"]
                        except Exception:
                            return None, res.status_code, body_text
                        if message.get("content"):
                            on_token(message["content"])
                        return message, 200, ""
                else:
                    async for line in res.aiter_lines():
                        if _consume_line(line):
                            break

        message: Dict[str, Any] = {
            "role": "assistant",
            "content": "".join(content_parts) if content_parts else None,
        }
        if message_extra:
            message.update(message_extra)
        if tool_calls_acc:
            message["tool_calls"] = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
        if stream_error and not content_parts and not tool_calls_acc:
            return None, stream_error_status or 200, stream_error
        return message, 200, ""


# ==========================================
# 2. GESTOR DE ALCANCE (SCOPE MANAGER)
# ==========================================

class ToolScopeManager:
    def __init__(self, mode: str = "project", project_root: str = "."):
        self.mode = mode.lower()
        self.project_root = Path(project_root).resolve()

    def set_scope(self, mode: str, project_root: Optional[str] = None):
        self.mode = mode.lower()
        if project_root:
            self.project_root = Path(project_root).resolve()
        console.print(f"[bold cyan]⚙ Scope actualizado:[/] Modo = [yellow]{self.mode.upper()}[/yellow] | Raíz = [green]{self.project_root}[/green]")

    def validate_path(self, target_path: str) -> tuple[bool, Path]:
        resolved_path = Path(target_path).resolve()
        if self.mode == "global":
            return True, resolved_path
        try:
            resolved_path.relative_to(self.project_root)
            return True, resolved_path
        except ValueError:
            return False, resolved_path


# ==========================================
# 3. GESTOR DE PROCESOS EN SEGUNDO PLANO
# ==========================================

@dataclass
class BackgroundProcess:
    id: int
    command: str
    process: asyncio.subprocess.Process
    start_time: float
    logs: List[str] = field(default_factory=list)
    task: Optional[asyncio.Task] = None

class ProcessManager:
    def __init__(self):
        self.processes: Dict[int, BackgroundProcess] = {}
        self._counter = 1
        self.completed_events: List[Dict[str, Any]] = []

    async def start_process(self, command: str, cwd: Optional[str] = None) -> BackgroundProcess:
        proc = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd
        )

        bg_proc = BackgroundProcess(
            id=self._counter,
            command=command,
            process=proc,
            start_time=time.time()
        )
        self._counter += 1

        # Capturador asíncrono de logs
        bg_proc.task = asyncio.create_task(self._read_stream(bg_proc))
        self.processes[bg_proc.id] = bg_proc
        return bg_proc

    async def _read_stream(self, bg_proc: BackgroundProcess):
        async def read_pipe(pipe):
            if not pipe:
                return
            while True:
                line = await pipe.readline()
                if not line:
                    break
                decoded = line.decode('utf-8', errors='replace').rstrip()
                bg_proc.logs.append(decoded)
                if len(bg_proc.logs) > 500:  # Límite de buffer
                    bg_proc.logs.pop(0)

        try:
            await asyncio.gather(
                read_pipe(bg_proc.process.stdout),
                read_pipe(bg_proc.process.stderr)
            )
        except Exception:
            pass
        finally:
            try:
                await bg_proc.process.wait()
                self.completed_events.append({
                    "id": bg_proc.id,
                    "command": bg_proc.command,
                    "code": bg_proc.process.returncode,
                    "pid": bg_proc.process.pid
                })
            except Exception:
                pass

    def pop_completed_events(self) -> List[Dict[str, Any]]:
        evts = list(self.completed_events)
        self.completed_events.clear()
        return evts

    def get_active_processes(self) -> List[BackgroundProcess]:
        return [p for p in self.processes.values() if p.process.returncode is None]

    def list_processes(self) -> List[Dict[str, Any]]:
        active = []
        for pid, p in list(self.processes.items()):
            is_running = p.process.returncode is None
            elapsed = int(time.time() - p.start_time)
            active.append({
                "id": p.id,
                "pid": p.process.pid,
                "command": p.command,
                "running": is_running,
                "elapsed_seconds": elapsed,
                "returncode": p.process.returncode
            })
        return active

    async def kill_process(self, proc_id: int) -> bool:
        if proc_id not in self.processes:
            return False
        bg_proc = self.processes[proc_id]
        if bg_proc.process.returncode is None:
            try:
                if sys.platform == "win32":
                    import subprocess
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(bg_proc.process.pid)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL
                    )
                else:
                    bg_proc.process.terminate()
                    await asyncio.sleep(0.2)
                    if bg_proc.process.returncode is None:
                        bg_proc.process.kill()
            except Exception:
                try:
                    bg_proc.process.kill()
                except Exception:
                    pass
        if bg_proc.task and not bg_proc.task.done():
            bg_proc.task.cancel()
        del self.processes[proc_id]
        return True

    async def kill_all(self) -> int:
        active = self.get_active_processes()
        count = 0
        for p in active:
            if await self.kill_process(p.id):
                count += 1
        return count

    def get_logs(self, proc_id: int, lines: int = 20) -> Optional[List[str]]:
        if proc_id in self.processes:
            return self.processes[proc_id].logs[-lines:]
        return None


# ==========================================
# 4. REGISTRO DE HERRAMIENTAS Y SUBAGENTES
# ==========================================

class ToolRegistry:
    def __init__(self, scope_manager: ToolScopeManager, review_policy: str = "ask", model_manager: Optional[ModelManager] = None):
        self.scope = scope_manager
        self.review_policy = review_policy
        self.model_manager = model_manager
        self.proc_manager = ProcessManager()
        self.tools: Dict[str, Callable] = {}
        self.schemas: List[Dict[str, Any]] = []
        self._register_default_tools()

    def register_tool(self, name: str, description: str, parameters: dict, function: Callable):
        self.tools[name] = function
        self.schemas.append({
            "type": "function",
            "function": {"name": name, "description": description, "parameters": parameters}
        })

    def _register_default_tools(self):
        self.register_tool(
            name="read_file",
            description="Lee el contenido de un archivo dentro del alcance permitido. Permite ver el archivo completo o un rango específico de líneas.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo a leer"},
                    "start_line": {"type": "integer", "description": "Línea inicial opcional (1-indexed)"},
                    "end_line": {"type": "integer", "description": "Línea final opcional (1-indexed)"}
                },
                "required": ["path"]
            },
            function=self._tool_read_file
        )
        self.register_tool(
            name="multi_edit",
            description="Crea o edita un archivo respetando los límites de contexto.",
            parameters={
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Ruta del archivo"},
                    "content": {"type": "string", "description": "Contenido a escribir"}
                },
                "required": ["path", "content"]
            },
            function=self._tool_multi_edit
        )
        self.register_tool(
            name="file_search",
            description="Busca archivos por patrón (ej. '*.py', '**/*.json').",
            parameters={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string", "description": "Patrón de búsqueda"},
                    "search_dir": {"type": "string", "description": "Directorio base opcional"}
                },
                "required": ["pattern"]
            },
            function=self._tool_file_search
        )
        self.register_tool(
            name="bash",
            description="Ejecuta comandos bash en la terminal. Soporta ejecución síncrona o en segundo plano (background).",
            parameters={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Comando bash a ejecutar"},
                    "background": {"type": "boolean", "description": "Establece en True para ejecutar en segundo plano sin bloquear."}
                },
                "required": ["command"]
            },
            function=self._tool_bash
        )
        self.register_tool(
            name="process_list",
            description="Muestra los comandos activos o completados que se ejecutan en segundo plano.",
            parameters={"type": "object", "properties": {}},
            function=self._tool_process_list
        )
        self.register_tool(
            name="process_kill",
            description="Termina o apaga un proceso en segundo plano especificando su ID.",
            parameters={
                "type": "object",
                "properties": {
                    "process_id": {"type": "integer", "description": "ID del proceso en segundo plano (no el PID de OS)"}
                },
                "required": ["process_id"]
            },
            function=self._tool_process_kill
        )
        self.register_tool(
            name="process_logs",
            description="Obtiene las últimas líneas de salida de un proceso en segundo plano.",
            parameters={
                "type": "object",
                "properties": {
                    "process_id": {"type": "integer", "description": "ID del proceso"},
                    "lines": {"type": "integer", "description": "Número de líneas a consultar (default: 20)"}
                },
                "required": ["process_id"]
            },
            function=self._tool_process_logs
        )
        self.register_tool(
            name="subagent_run",
            description="Delega una sub-tarea compleja a un subagente con su propio ciclo de contexto y herramientas.",
            parameters={
                "type": "object",
                "properties": {
                    "task_description": {"type": "string", "description": "Instrucción detallada para el subagente"}
                },
                "required": ["task_description"]
            },
            function=self._tool_subagent_run
        )

    async def _tool_read_file(self, path: Optional[str] = None, file_path: Optional[str] = None, start_line: Optional[int] = None, end_line: Optional[int] = None, **kwargs) -> str:
        target = path or file_path or kwargs.get("file") or kwargs.get("filename")
        if not target:
            return "ERROR: Se requiere el parámetro 'path' con la ruta del archivo a leer."

        valid, target_path = self.scope.validate_path(target)
        if not valid:
            return f"CANCELADO: La ruta '{target}' está fuera del alcance (scope) permitido ({self.scope.mode.upper()})."

        if not target_path.exists():
            return f"ERROR: El archivo '{target_path}' no existe."
        if not target_path.is_file():
            return f"ERROR: '{target_path}' es un directorio, no un archivo."

        try:
            content = None
            for enc in ("utf-8", "cp1252", "latin-1"):
                try:
                    content = target_path.read_text(encoding=enc)
                    break
                except UnicodeDecodeError:
                    continue
            if content is None:
                return f"ERROR: No se pudo decodificar el archivo '{target_path}' con codificaciones estándar."

            lines = content.splitlines()
            total_lines = len(lines)

            s_idx = max(1, int(start_line)) if start_line else 1
            e_idx = min(total_lines, int(end_line)) if end_line else total_lines

            if s_idx > total_lines:
                return f"AVISO: El archivo tiene {total_lines} líneas. La línea de inicio {s_idx} está fuera de rango."

            selected_lines = lines[s_idx - 1:e_idx]
            numbered = [f"{s_idx + i}: {line}" for i, line in enumerate(selected_lines)]
            
            result = "\n".join(numbered)
            if len(result) > 40000:
                result = result[:40000] + f"\n... [Contenido truncado. Archivo tiene {total_lines} líneas]"

            header = f"--- Archivo: {target_path} (Líneas {s_idx}-{e_idx} de {total_lines}) ---\n"
            return header + result
        except Exception as e:
            return f"ERROR al leer archivo '{target_path}': {str(e)}"

    async def _tool_multi_edit(self, path: Optional[str] = None, content: Optional[str] = None, file_path: Optional[str] = None, text: Optional[str] = None, **kwargs) -> str:
        target = path or file_path or kwargs.get("file") or kwargs.get("filename")
        if not target:
            return "ERROR: Se requiere el parámetro 'path' para editar el archivo."
        body = content if content is not None else (text if text is not None else kwargs.get("code", ""))

        valid, target_path = self.scope.validate_path(target)
        if not valid:
            return f"CANCELADO: La ruta '{target}' está fuera del alcance (scope) permitido ({self.scope.mode.upper()})."

        if self.review_policy == "ask":
            if not Confirm.ask(f"[bold magenta]¿Permitir escritura en '{target_path}'?[/bold magenta]"):
                return "CANCELADO: El usuario denegó la edición."

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(body, encoding="utf-8")
            return f"ÉXITO: Archivo guardado en '{target_path}'."
        except Exception as e:
            return f"ERROR al escribir archivo: {str(e)}"

    async def _tool_file_search(self, pattern: Optional[str] = None, search_dir: Optional[str] = None, **kwargs) -> str:
        pat = pattern or kwargs.get("query") or kwargs.get("name") or kwargs.get("glob") or "*"
        s_dir = search_dir or kwargs.get("dir") or kwargs.get("directory") or kwargs.get("path")
        start_dir = s_dir or str(self.scope.project_root if self.scope.mode == "project" else ".")
        valid, base_path = self.scope.validate_path(start_dir)
        if not valid:
            return f"CANCELADO: La búsqueda está fuera del alcance (scope) activo ({self.scope.mode.upper()})."

        if not base_path.exists():
            return f"ERROR: El directorio '{base_path}' no existe."

        try:
            matches = [str(p) for p in base_path.rglob(pat)]
        except Exception:
            try:
                matches = [str(p) for p in base_path.rglob("*") if pat.lower() in p.name.lower()]
            except Exception as e:
                return f"ERROR en patrón de búsqueda '{pat}': {str(e)}"

        if not matches:
            return f"No se encontraron archivos coincidentes con '{pat}' en '{base_path}'."
        
        limit = 25
        result_text = f"Encontrados {len(matches)} archivo(s) con patrón '{pat}':\n" + "\n".join(matches[:limit])
        if len(matches) > limit:
            result_text += f"\n... (+{len(matches) - limit} más)"
        return result_text

    async def _tool_bash(self, command: Optional[str] = None, background: bool = False, timeout: float = 1.0, **kwargs) -> str:
        cmd_str = command or kwargs.get("cmd") or kwargs.get("script")
        if not cmd_str:
            return "ERROR: Se requiere el parámetro 'command' para ejecutar en la terminal."

        if self.review_policy == "ask":
            bg_text = " (en SEGUNDO PLANO)" if background else ""
            if not Confirm.ask(f"[bold magenta]¿Permitir ejecución del comando{bg_text} '{cmd_str}'?[/bold magenta]"):
                return "CANCELADO: El usuario no autorizó la ejecución."

        cwd = str(self.scope.project_root) if self.scope.mode == "project" else None

        bg_proc = await self.proc_manager.start_process(cmd_str, cwd=cwd)

        # Detección inmediata de servidores o daemons para no esperar
        cmd_clean = cmd_str.strip().lower()
        is_daemon = background or any(k in cmd_clean for k in (
            "http.server", "run dev", "npm start", "yarn start", "uvicorn", 
            "flask run", "vite", "nodemon", "next dev", "streamlit run", "serve -s"
        )) or cmd_clean.endswith("&")

        if is_daemon:
            console.print(Panel(
                f"[bold yellow]⚡ PROCESO EN SEGUNDO PLANO INICIADO[/bold yellow]\n"
                f"ID: [bold cyan]{bg_proc.id}[/bold cyan] | PID: [dim]{bg_proc.process.pid}[/dim]\n"
                f"Comando: [white]{cmd_str}[/white]\n"
                f"[dim]Puedes seguir usando la IA. Para terminar escribe:[/dim] [bold red]stop {bg_proc.id}[/bold red]",
                border_style="yellow"
            ))
            return (
                f"⚡ PROCESO INICIADO EN SEGUNDO PLANO [ID={bg_proc.id} | PID={bg_proc.process.pid}]. "
                f"Comando: '{cmd_str}'. La IA y el usuario pueden seguir interactuando normalmente sin bloqueos. "
                f"Para ver logs: process_logs(process_id={bg_proc.id}), para terminarlo: process_kill(process_id={bg_proc.id}) o escribe 'stop {bg_proc.id}'."
            )

        try:
            await asyncio.wait_for(bg_proc.process.wait(), timeout=timeout)
            await asyncio.sleep(0.05)
            logs_str = "\n".join(bg_proc.logs).strip()
            if bg_proc.process.returncode != 0:
                return f"Comando finalizó con código {bg_proc.process.returncode}:\n{logs_str}"
            return logs_str or "Comando completado exitosamente sin salida."
        except asyncio.TimeoutError:
            console.print(Panel(
                f"[bold yellow]⚡ COMANDO EN EJECUCIÓN (SEGUNDO PLANO)[/bold yellow]\n"
                f"ID: [bold cyan]{bg_proc.id}[/bold cyan] | PID: [dim]{bg_proc.process.pid}[/dim]\n"
                f"Comando: [white]{command}[/white]\n"
                f"[dim]El comando sigue ejecutándose. La IA y la terminal están disponibles para seguir utilizándose.[/dim]\n"
                f"Para detenerlo escribe: [bold red]stop {bg_proc.id}[/bold red] o pídeselo a la IA.",
                border_style="yellow"
            ))
            return (
                f"⚡ El comando continúa ejecutándose en segundo plano [ID={bg_proc.id} | PID={bg_proc.process.pid}]. "
                f"Comando: '{command}'. La IA y el usuario pueden seguir utilizándose libremente sin interrupción. "
                f"Puedes consultar sus salidas con process_logs({bg_proc.id}) o detenerlo con process_kill({bg_proc.id})."
            )

    async def _tool_process_list(self) -> str:
        procs = self.proc_manager.list_processes()
        if not procs:
            return "No hay procesos registrados en segundo plano."
        return json.dumps(procs, indent=2)

    async def _tool_process_kill(self, process_id: Any) -> str:
        try:
            pid_int = int(process_id)
        except (ValueError, TypeError):
            return f"ERROR: ID de proceso inválido '{process_id}'."
        success = await self.proc_manager.kill_process(pid_int)
        if success:
            return f"ÉXITO: Proceso en segundo plano ID={pid_int} fue detenido/terminado con éxito."
        return f"ERROR: No se encontró ningún proceso activo con ID={pid_int}."

    async def _tool_process_logs(self, process_id: Any, lines: int = 20) -> str:
        try:
            pid_int = int(process_id)
            lines_int = int(lines)
        except (ValueError, TypeError):
            return "ERROR: Parámetros inválidos para process_logs."
        logs = self.proc_manager.get_logs(pid_int, lines_int)
        if logs is None:
            return f"ERROR: Proceso ID={pid_int} no encontrado."
        if not logs:
            return f"El proceso ID={pid_int} aún no ha producido salidas."
        return "\n".join(logs)

    async def _tool_subagent_run(self, task_description: str) -> str:
        if not self.model_manager:
            return "ERROR: No hay ModelManager disponible para el subagente."

        console.print(Panel(f"[bold yellow]🤖 Subagente iniciado para tarea:[/bold yellow]\n{task_description}", border_style="yellow"))

        subagent_messages = [
            {"role": "system", "content": "Eres un subagente especializado. Resuelve la tarea de forma autónoma usando las herramientas a tu disposición y devuelve una síntesis del resultado."},
            {"role": "user", "content": task_description}
        ]

        subagent_schemas = [s for s in self.schemas if s["function"]["name"] != "subagent_run"]

        max_turns = 5
        for _ in range(max_turns):
            response = await self.model_manager.generate_response(messages=subagent_messages, tools=subagent_schemas)
            if not response:
                detail = self.model_manager.last_error or "sin detalles del servidor"
                return f"ERROR: El subagente no pudo completar la tarea. Detalle: {detail}"

            subagent_messages.append(response)

            tool_calls = response.get("tool_calls")
            if tool_calls:
                for call in tool_calls:
                    fname = call["function"]["name"]
                    args = call["function"]["arguments"]
                    if isinstance(args, str):
                        args = json.loads(args)

                    console.print(f"[dim yellow]🤖 Subagente ejecutando herramienta:[/] [bold]{fname}[/bold]")
                    res = await self.execute_tool(fname, args)

                    subagent_messages.append({
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "name": fname,
                        "content": str(res)
                    })
            else:
                final_content = response.get("content", "Subagente finalizó la tarea sin respuesta explícita.")
                console.print(Panel(f"[bold green]✔ Subagente completó la tarea.[/bold green]", border_style="green"))
                return f"RESULTADO DEL SUBAGENTE: {final_content}"

        return "AVISO: El subagente alcanzó el límite máximo de turnos de ejecución."

    async def execute_tool(self, name: str, arguments: dict) -> str:
        if name not in self.tools:
            return f"ERROR: Herramienta '{name}' no disponible."
        if not isinstance(arguments, dict):
            arguments = {}
        try:
            return await self.tools[name](**arguments)
        except TypeError as te:
            return f"ERROR de argumentos al invocar '{name}': {str(te)}. Revisa los parámetros requeridos."
        except Exception as e:
            return f"ERROR al ejecutar la herramienta '{name}': {str(e)}"


# ==========================================
# 5. APLICACIÓN CLI INTERACTIVA
# ==========================================

class TerminalApp:
    def __init__(self):
        self.model_manager = ModelManager()
        self.scope = ToolScopeManager(mode="project", project_root=os.getcwd())
        self.registry = ToolRegistry(scope_manager=self.scope, review_policy="ask", model_manager=self.model_manager)
        self.messages: List[Dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "Eres Ghost Agent, un agente de ingeniería de software autónomo y altamente proactivo integrado en Ghost CLI.\n\n"
                    "DIRECTIVAS Y MENTALIDAD DE AGENTE:\n"
                    "1. Eres un AGENTE AUTÓNOMO, no un simple chatbot pasivo: cuando el usuario te plantee un problema o una tarea, "
                    "no te limites a explicar la teoría; investiga activamente con `read_file` y `file_search`, crea o edita archivos con `multi_edit`, "
                    "y ejecuta pruebas, scripts o comandos con `bash`.\n"
                    "2. HERRAMIENTA `read_file`: Antes de modificar un archivo o responder sobre él, utiliza SIEMPRE `read_file` para "
                    "inspeccionar el código existente y entender el contexto completo.\n"
                    "3. CONVERSACIÓN CONCURRENTE / NO BLOQUEANTE: Los comandos de terminal de larga duración o servidores se ejecutan en segundo plano. "
                    "Esto significa que TÚ y el usuario pueden seguir conversando, revisando archivos y trabajando libremente mientras los comandos se ejecutan.\n"
                    "4. CONTROL DE PROCESOS: Si el usuario te pide detener, apagar o cancelar un servidor o comando en ejecución, invoca de inmediato "
                    "`process_kill(process_id=...)`.\n"
                    "5. SÉ CONCISO Y TÉCNICO: Explica con claridad tus acciones y los resultados de tus herramientas."
                )
            }
        ]

    async def configure_models_menu(self):
        console.clear()
        console.print(Panel("[bold cyan]⚙ CONFIGURACIÓN DE MODELOS Y ENDPOINTS[/bold cyan]"))
        console.print("1. [bold yellow]Add Local Models[/bold yellow] (Ollama, llama.cpp, vLLM)")
        console.print("2. [bold magenta]Add API Models[/bold magenta] (UnoRouter, OpenRouter, Google, OpenAI, DeepSeek)")
        console.print("3. [bold green]Seleccionar Modelo Activo[/bold green] (Buscador / Random Free)")
        console.print("4. Volver al chat principal")

        choice = Prompt.ask("\nSelecciona una opción", choices=["1", "2", "3", "4"], default="1")

        if choice == "1":
            url = Prompt.ask("Ingresa Endpoint URL", default="http://localhost:11434/v1")
            name = Prompt.ask("Nombre identificador para este server local", default="Ollama Local")
            await self.model_manager.add_local_endpoint(name, url)

        elif choice == "2":
            provider = Prompt.ask(
                "Proveedor API", 
                choices=["unorouter", "openrouter", "google", "openai", "deepseek"], 
                default="unorouter"
            )
            console.print("[yellow]Ingresa tu API Key (los caracteres se mostrarán como *):[/yellow]")
            
            real_key = await pt_prompt("🔑 API Key > ", is_password=True)
            custom_url = Prompt.ask("Base URL opcional (presiona Enter para usar la default)", default="")
            
            if real_key.strip():
                await self.model_manager.add_api_endpoint(provider, real_key.strip(), base_url=custom_url if custom_url else None)
            else:
                console.print("[bold red]❌ La API Key no puede estar vacía.[/bold red]")

        elif choice == "3":
            await self.model_manager.select_active_model_interactively()
            Prompt.ask("\nPresiona Enter para continuar")

    def configure_scope_menu(self):
        console.clear()
        console.print(Panel("[bold yellow]⚙ CONFIGURACIÓN DE ALCANCE (SCOPE)[/bold yellow]"))
        console.print("1. [green]Modo Proyecto[/green] (Restringido solo a la carpeta del proyecto)")
        console.print("2. [red]Modo Global[/red] (Acceso libre a todo el sistema)")
        
        choice = Prompt.ask("Selecciona una opción", choices=["1", "2"], default="1")

        if choice == "1":
            path_input = Prompt.ask("Ingresa la ruta raíz del proyecto", default=os.getcwd())
            self.scope.set_scope(mode="project", project_root=path_input)
        else:
            if Confirm.ask("[bold red]⚠️ ¿Dar acceso global a todo el equipo?[/bold red]"):
                self.scope.set_scope(mode="global")

    def show_processes_table(self):
        procs = self.registry.proc_manager.list_processes()
        if not procs:
            console.print("[yellow]No hay procesos registrados.[/yellow]")
            return

        table = Table(title="⚡ Procesos Registrados")
        table.add_column("ID", style="cyan", justify="center")
        table.add_column("PID (OS)", style="dim")
        table.add_column("Comando", style="white")
        table.add_column("Estado", style="bold")
        table.add_column("Tiempo", justify="right")

        for p in procs:
            status = "[bold green]RUNNING[/bold green]" if p["running"] else f"[bold red]EXITED ({p['returncode']})[/bold red]"
            table.add_row(
                str(p["id"]),
                str(p["pid"]),
                p["command"],
                status,
                f"{p['elapsed_seconds']}s"
            )
        console.print(table)

    async def main_loop(self):
        console.clear()
        
        ghost_pixel_banner = """
  [bold cyan]███████████[/bold cyan]
[bold cyan]███████████████[/bold cyan]
[bold cyan]████  ████  ███[/bold cyan]
[bold cyan]████  ████  ███[/bold cyan]    [bold cyan]G H O S T   C L I[/bold cyan]
[bold cyan]███████████████[/bold cyan]    [dim]=================[/dim]
[bold cyan]███████████████[/bold cyan]    [bold yellow]AI Terminal Workspace[/bold yellow]
[bold cyan]███ ███ ███ ███[/bold cyan]
 [bold cyan]█   █   █   █[/bold cyan]
        """
        
        console.print(ghost_pixel_banner)
        console.print(Panel(
            "Comandos de la CLI:\n"
            " • [bold yellow]models[/bold yellow]: Configurar API Keys / Seleccionar modelo\n"
            " • [bold yellow]ps[/bold yellow]: Ver los procesos en segundo plano\n"
            " • [bold yellow]stop[/bold yellow] / [bold yellow]kill [id|all][/bold yellow]: Terminar procesos en ejecución\n"
            " • [bold yellow]logs [id][/bold yellow]: Consultar logs de un proceso en ejecución\n"
            " • [bold yellow]!<comando>[/bold yellow]: Ejecutar comando de terminal directamente\n"
            " • [bold yellow]scope[/bold yellow]: Cambiar alcance (Proyecto/Global)\n"
            " • [bold yellow]exit[/bold yellow]: Salir",
            title="[bold cyan]👻 GHOST CLI[/bold cyan]",
            border_style="cyan"
        ))

        while True:
            try:
                # Comprobar si algún proceso en segundo plano terminó recientemente
                completed = self.registry.proc_manager.pop_completed_events()
                for c in completed:
                    if c["code"] == 0:
                        console.print(f"[bold green]✔ El proceso [ID {c['id']}: '{c['command']}'] completó exitosamente (código 0).[/bold green]")
                    else:
                        console.print(f"[bold red]❌ El proceso [ID {c['id']}: '{c['command']}'] terminó con código {c['code']}.[/bold red]")

                active_procs = self.registry.proc_manager.get_active_processes()
                if active_procs:
                    procs_summary = ", ".join([
                        f"ID {p.id} ('{p.command[:25]}...')" if len(p.command) > 25 else f"ID {p.id} ('{p.command}')"
                        for p in active_procs
                    ])
                    console.print(
                        f"[bold yellow]⚡ En ejecución ({len(active_procs)}):[/bold yellow] [cyan]{procs_summary}[/cyan] "
                        f"— [dim]Escribe [bold red]stop[/bold red] o [bold red]kill <id>[/bold red] para terminar[/dim]"
                    )

                active_mode_str = "🎲 RANDOM FREE" if self.model_manager.is_random_free_mode else "SINGLE"
                running_badge = f" | [bold yellow]⚡ {len(active_procs)} corriendo[/bold yellow]" if active_procs else ""
                active_str = f"Model: {self.model_manager.active_model or 'Sin modelo'} [{active_mode_str}]{running_badge}"
                
                console.print(f"\n[bold magenta]Ghost-CLI ({self.scope.mode.upper()} | {active_str})[/bold magenta]")
                user_input = await pt_prompt("> ")

                raw_input = user_input.strip()
                if not raw_input:
                    continue

                cmd_lower = raw_input.lower()

                if cmd_lower == "exit":
                    active_now = self.registry.proc_manager.get_active_processes()
                    if active_now:
                        console.print(f"[yellow]Terminando {len(active_now)} proceso(s) antes de salir...[/yellow]")
                        await self.registry.proc_manager.kill_all()
                    console.print("[yellow]Cerrando sesión...[/yellow]")
                    break

                if cmd_lower == "models":
                    await self.configure_models_menu()
                    continue

                if cmd_lower == "scope":
                    self.configure_scope_menu()
                    continue

                if cmd_lower == "ps":
                    self.show_processes_table()
                    continue

                # Terminar procesos: stop o kill (sin parámetros)
                if cmd_lower in ("stop", "kill"):
                    active_now = self.registry.proc_manager.get_active_processes()
                    if not active_now:
                        console.print("[yellow]No hay procesos en ejecución para terminar.[/yellow]")
                    elif len(active_now) == 1:
                        target = active_now[0]
                        ok = await self.registry.proc_manager.kill_process(target.id)
                        if ok:
                            console.print(f"[bold green]✔ Proceso [ID {target.id}: '{target.command}'] terminado con éxito.[/bold green]")
                        else:
                            console.print(f"[bold red]❌ No se pudo terminar el proceso ID {target.id}.[/bold red]")
                    else:
                        choices = [f"ID {p.id}: {p.command}" for p in active_now] + ["Detener todos", "Cancelar"]
                        selected = await inquirer.select(
                            message="¿Qué proceso deseas terminar?",
                            choices=choices
                        ).execute_async()
                        if selected == "Detener todos":
                            count = await self.registry.proc_manager.kill_all()
                            console.print(f"[bold green]✔ Se terminaron {count} procesos.[/bold green]")
                        elif selected != "Cancelar":
                            sel_id = int(selected.split(":")[0].replace("ID", "").strip())
                            ok = await self.registry.proc_manager.kill_process(sel_id)
                            if ok:
                                console.print(f"[bold green]✔ Proceso ID {sel_id} terminado con éxito.[/bold green]")
                    continue

                # Terminar procesos con argumentos: kill <id>, stop <id>, kill all, stop all
                if cmd_lower.startswith("kill ") or cmd_lower.startswith("stop "):
                    parts = raw_input.split(maxsplit=1)
                    target = parts[1].strip()
                    if target.lower() == "all":
                        count = await self.registry.proc_manager.kill_all()
                        console.print(f"[bold green]✔ Se terminaron {count} procesos.[/bold green]")
                    elif target.isdigit():
                        pid = int(target)
                        ok = await self.registry.proc_manager.kill_process(pid)
                        if ok:
                            console.print(f"[bold green]✔ Proceso ID {pid} finalizado con éxito.[/bold green]")
                        else:
                            console.print(f"[bold red]❌ No se encontró proceso activo con ID {pid}.[/bold red]")
                    else:
                        console.print("[yellow]Uso correcto: stop <id>, kill <id> o stop all[/yellow]")
                    continue

                # Ver logs de procesos: logs o logs <id>
                if cmd_lower == "logs" or cmd_lower.startswith("logs "):
                    parts = raw_input.split()
                    active_now = self.registry.proc_manager.get_active_processes()
                    if len(parts) == 1:
                        if not active_now:
                            console.print("[yellow]No hay procesos activos para consultar logs.[/yellow]")
                        else:
                            pid = active_now[0].id
                            logs = self.registry.proc_manager.get_logs(pid, lines=25)
                            content = "\n".join(logs) if logs else "Sin salida aún."
                            console.print(Panel(content, title=f"[bold cyan]Logs Proceso ID {pid}[/bold cyan]", border_style="cyan"))
                    elif len(parts) == 2 and parts[1].isdigit():
                        pid = int(parts[1])
                        logs = self.registry.proc_manager.get_logs(pid, lines=25)
                        if logs is None:
                            console.print(f"[bold red]❌ No se encontró proceso con ID {pid}.[/bold red]")
                        else:
                            content = "\n".join(logs) if logs else "Sin salida aún."
                            console.print(Panel(content, title=f"[bold cyan]Logs Proceso ID {pid}[/bold cyan]", border_style="cyan"))
                    else:
                        console.print("[yellow]Uso: logs [id][/yellow]")
                    continue

                # Ejecución directa de comandos en terminal con ! o bash
                if raw_input.startswith("!") or cmd_lower.startswith("bash "):
                    direct_cmd = raw_input[1:].strip() if raw_input.startswith("!") else raw_input[5:].strip()
                    if direct_cmd:
                        bg_flag = direct_cmd.endswith("&")
                        if bg_flag:
                            direct_cmd = direct_cmd[:-1].strip()
                        res = await self.registry._tool_bash(direct_cmd, background=bg_flag)
                        console.print(res)
                    continue

                if not self.model_manager.active_model:
                    console.print("[bold yellow]⚠️ Configura un modelo en 'models' antes de enviar mensajes.[/bold yellow]")
                    continue

                self.messages.append({"role": "user", "content": raw_input})

                # Bucle de interacción con el modelo
                while True:
                    streamed = {"started": False}

                    def _on_token(chunk: str):
                        if not streamed["started"]:
                            streamed["started"] = True
                            console.print("\n[bold cyan]Ghost AI:[/bold cyan] ", end="")
                        console.print(chunk, end="", highlight=False)

                    console.print(f"[dim]⏳ Pensando con {self.model_manager.active_model}...[/dim]")
                    response_msg = await self.model_manager.generate_response(
                        messages=self.messages,
                        tools=self.registry.schemas,
                        on_token=_on_token,
                    )

                    if streamed["started"]:
                        console.print()

                    if not response_msg:
                        detail = self.model_manager.last_error or "sin detalles del servidor"
                        console.print(
                            f"[bold red]❌ No se recibió respuesta del modelo.[/bold red]\n"
                            f"[red]   Detalle:[/red] {detail}"
                        )
                        break

                    self.messages.append(response_msg)

                    if response_msg.get("content") and not streamed["started"]:
                        console.print(Panel(response_msg["content"], title="[bold cyan]Ghost AI[/bold cyan]", border_style="cyan"))

                    tool_calls = response_msg.get("tool_calls")
                    if tool_calls:
                        console.print("\n[bold yellow]🛠️ Ejecutando herramientas...[/bold yellow]")

                        for tool_call in tool_calls:
                            func_name = tool_call["function"]["name"]
                            
                            args = tool_call["function"]["arguments"]
                            if isinstance(args, str):
                                try:
                                    args = json.loads(args)
                                except Exception:
                                    args = {}
                            if not isinstance(args, dict):
                                args = {}

                            tool_result = await self.registry.execute_tool(func_name, args)

                            self.messages.append({
                                "role": "tool",
                                "tool_call_id": tool_call["id"],
                                "name": func_name,
                                "content": str(tool_result)
                            })
                    else:
                        break

            except KeyboardInterrupt:
                active_now = self.registry.proc_manager.get_active_processes()
                if active_now:
                    await self.registry.proc_manager.kill_all()
                console.print("\n[yellow]Cerrando Ghost CLI...[/yellow]")
                break

if __name__ == "__main__":
    app = TerminalApp()
    asyncio.run(app.main_loop())