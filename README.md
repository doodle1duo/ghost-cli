# 👻 Ghost CLI

**Agente de escritorio para Windows con interfaz gráfica, terminal y control real de la PC.**

Ghost combina un chat con modelos de IA (compatibles con la API de OpenAI), ejecución de herramientas, control de mouse/teclado/ventanas, capturas de pantalla, voz y control remoto desde el celular.

![Ghost CLI](assets/screenshot.png)

---

## ✨ Características

- **Interfaz de escritorio** con sidebar de proyectos/chats, historial persistente y compositor estilo agent.
- **CLI integrada** (`ghost --cli`) con streaming, historial de contexto y comandos rápidos.
- **Control de la PC**:
  - Capturas de pantalla y lectura visual del escritorio.
  - Mover, hacer clic, arrastrar y hacer scroll con el mouse.
  - Escribir texto, pulsar teclas y atajos.
  - Listar y enfocar ventanas.
- **Herramientas de desarrollo**:
  - Leer, crear y editar archivos.
  - Buscar archivos.
  - Ejecutar comandos en terminal (síncronos o en segundo plano).
  - Listar, ver logs y detener procesos.
- **Streaming de respuestas** en tiempo real.
- **Reintentos automáticos** ante fallos temporales (429/5xx/timeouts), con el error real visible en el chat.
- **Compatibilidad con Gemini 3/4**: conserva y repara automáticamente las `thought_signature` de las llamadas a herramientas.
- **Capturas con coordenadas exactas**: informa tamaño real, tamaño de la imagen enviada y factores de conversión para que el modelo pulse en el sitio correcto.
- **Voz (TTS)** y notificaciones nativas.
- **Control remoto por celular** mediante QR y token, en la misma red Wi-Fi.
- **Modos de seguridad**: autónomo o con confirmación antes de acciones sensibles.

---

## 🖥️ Requisitos

- **Windows 10/11** (el control de PC usa APIs de Windows).
- **Python 3.10 o superior**.
- Conexión a Internet y una API key de un proveedor compatible con OpenAI.

> Algunas funciones (control de teclado global, foco de ventanas) pueden requerir ejecutar la app **como administrador**, según la configuración del sistema.

---

## 🚀 Instalación

```powershell
git clone https://github.com/doodle1duo/ghost-cli.git
cd ghost-cli

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
```

Instalación como comando `ghost` (recomendado para desarrollo):

```powershell
pip install -e .
```

---

## ▶️ Uso

### Interfaz gráfica

```powershell
python launcher.py
```

o, si instalaste el paquete:

```powershell
ghost
```

### Terminal

```powershell
python launcher.py --cli
```

o:

```powershell
ghost --cli
```

Comandos de la CLI:

| Comando | Descripción |
| --- | --- |
| `models` | Configurar API keys y seleccionar modelo |
| `ps` | Ver procesos en segundo plano |
| `stop` / `kill` | Detener procesos |
| `logs` | Ver logs de un proceso |
| `!<comando>` | Ejecutar un comando de terminal directamente |
| `scope` | Cambiar alcance (proyecto/global) |
| `exit` | Salir |

### Control remoto

1. Abre la app de escritorio.
2. Pulsa **Remoto: OFF** para activarlo.
3. Escanea el QR con el celular (misma red Wi-Fi).
4. Desde el móvil puedes escribir, ver el streaming y detener el turno.

---

## 🔑 Configuración del modelo

Abre **Modelos** en la interfaz y añade un endpoint compatible con OpenAI:

- **Google Gemini**: `https://generativelanguage.googleapis.com/v1beta/openai`
- **OpenRouter**: `https://openrouter.ai/api/v1`
- **Ollama**: `http://localhost:11434/v1`
- **LM Studio**: `http://localhost:1234/v1`
- Cualquier otro proveedor con `/chat/completions`.

Las claves y la configuración se guardan **solo en tu equipo**:

```
%USERPROFILE%\.ghost_cli\config.json
```

El historial de chats se guarda en:

```
%USERPROFILE%\.ghost_app\chats.json
```

> Nunca subas esos archivos al repositorio. Ya están cubiertos por `.gitignore`.

---

## 🛡️ Seguridad y control de la PC

Ghost puede ejecutar acciones reales sobre tu equipo. Ten en cuenta:

- Usa el **modo Confirmar** si no quieres que actúe sin preguntar.
- Pulsa **ESC** o **Detener** para cancelar el turno.
- El control remoto usa un token aleatorio, pero está pensado para **redes locales de confianza**. No lo expongas directamente a Internet.
- Revisa siempre los comandos y acciones antes de aprobarlos.

Si encuentras una vulnerabilidad, consulta [SECURITY.md](SECURITY.md).

---

## 🧠 Cómo funciona

```
launcher.py        Punto de entrada (GUI o CLI)
app.py             Interfaz Tkinter, historial, agente y control remoto
main.py            Motor del agente, proveedores, herramientas y CLI
pc_control.py      Capturas, mouse, teclado y ventanas
remote.py          Servidor local + interfaz web para el celular
voice.py           Texto a voz
notifications.py   Notificaciones nativas
fonts/             Tipografías incluidas (SIL OFL)
assets/            Capturas para la documentación
```

Flujo básico:

1. El usuario escribe una instrucción.
2. El modelo recibe el historial y el esquema de herramientas.
3. Si pide herramientas, Ghost las ejecuta (con confirmación según el modo).
4. Los resultados vuelven al modelo.
5. La respuesta se muestra en streaming y, opcionalmente, se lee en voz alta.

---

## 🧩 Solución de problemas

| Problema | Solución |
| --- | --- |
| `401` / `403` | Revisa la API key y el endpoint en **Modelos**. |
| `429` / `503` | Ghost reintenta automáticamente; si persiste, cambia de modelo. |
| Error de `thought_signature` con Gemini | Ya se conserva y repara automáticamente; actualiza a la última versión. |
| La IA pulsa en el sitio equivocado | Revisa los factores `x_pantalla`/`y_pantalla` que devuelve `pc_screenshot`. |
| No se oye la voz | Comprueba las voces de Windows y que `pyttsx3` esté instalado. |
| El control remoto no abre | Verifica que el firewall permita Python en la red local. |
| `tkinter` no encontrado | Reinstala Python marcando **tcl/tk and IDLE**. |

---

## 🤝 Contribuir

Las contribuciones son bienvenidas. Lee [CONTRIBUTING.md](CONTRIBUTING.md) antes de abrir un Pull Request.

---

## 📄 Licencia

Código bajo licencia **MIT**. Consulta [LICENSE](LICENSE).

Las tipografías incluidas en `fonts/` están bajo **SIL Open Font License 1.1**; consulta los archivos de licencia en esa carpeta.

---

Hecho con 👻 para automatizar de verdad, no solo conversar.
