# Contribuir a Ghost CLI

¡Gracias por tu interés! Este documento resume cómo preparar el entorno, qué
estilo seguir y cómo enviar cambios.

## Requisitos

- Windows 10/11 (la app de escritorio usa APIs de Windows).
- Python 3.10 o superior.
- Git.

## Preparar el entorno

```powershell
git clone https://github.com/doodle1duo/ghost-cli.git
cd ghost-cli

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
pip install -e .
```

Comprueba que la app arranca:

```powershell
python launcher.py
python launcher.py --cli
```

## Estructura del proyecto

| Archivo | Responsabilidad |
| --- | --- |
| `launcher.py` | Punto de entrada de la GUI y la CLI. |
| `app.py` | Interfaz Tkinter, historial, agente y control remoto. |
| `main.py` | Motor del agente, proveedores, herramientas y CLI. |
| `pc_control.py` | Capturas, mouse, teclado y ventanas. |
| `remote.py` | Servidor local y web para el celular. |
| `voice.py` | Texto a voz. |
| `notifications.py` | Notificaciones nativas. |

## Estilo

- Sigue el estilo y la estructura del código existente.
- Usa nombres descriptivos y comentarios solo cuando aporten contexto.
- Mantén la compatibilidad con Python 3.10+.
- No introduzcas dependencias nuevas sin justificarlo en el Pull Request.
- No rompas el flujo de streaming, los reintentos ni la preservación de
  `thought_signature` de Gemini.

## Pruebas antes de enviar un cambio

Como mínimo:

```powershell
python -m py_compile app.py main.py pc_control.py launcher.py voice.py notifications.py remote.py
python launcher.py --cli
```

Si tu cambio afecta al agente, a las herramientas o a la interfaz, prueba también
la app de escritorio y describe en el PR qué casos has verificado.

## Seguridad

- **Nunca** incluyas API keys, tokens, historiales de chat ni capturas con datos
  personales.
- No subas `~/.ghost_cli/config.json` ni `~/.ghost_app/chats.json`.
- Para vulnerabilidades, sigue [SECURITY.md](SECURITY.md) en lugar de abrir un
  issue público.

## Pull Requests

1. Haz un fork y crea una rama descriptiva (`fix/retry-backoff`,
   `feat/remote-auth`, etc.).
2. Mantén los cambios centrados en un único tema.
3. Actualiza la documentación si cambias el comportamiento o la configuración.
4. Explica en el PR el problema, la solución y cómo lo has probado.
5. Asegúrate de que no se filtran secretos ni archivos generados.

## Licencia

Al contribuir aceptas que tu aportación se publique bajo la licencia MIT del
proyecto.
