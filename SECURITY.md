# Política de seguridad

## Versiones soportadas

Ghost CLI está en desarrollo activo. Se aceptan informes de seguridad sobre la
última versión publicada y sobre la rama `main`.

| Versión | Soporte |
| --- | --- |
| `main` (última) | ✅ |
| Versiones anteriores | ❌ |

## Cómo reportar una vulnerabilidad

**No abras un issue público** para vulnerabilidades de seguridad.

Usa una de estas vías privadas:

1. **GitHub Security Advisories**: en el repositorio, ve a
   *Security → Advisories → New draft security advisory*.
2. Si no está disponible, contacta al mantenedor por el medio indicado en su
   perfil de GitHub.

Incluye, si es posible:

- Descripción del problema y su impacto.
- Pasos para reproducirlo o una prueba de concepto.
- Versión, sistema operativo y configuración afectada.
- Cualquier mitigación que hayas identificado.

Intentaremos confirmar la recepción en un plazo de 72 horas y coordinar contigo
la divulgación responsable.

## Alcance

Ghost CLI puede ejecutar comandos, modificar archivos y controlar el mouse y el
teclado del equipo. Por diseño, es una herramienta potente: los riesgos derivados
de dar acceso al agente a acciones destructivas **no se consideran
vulnerabilidades**, salvo que permitan saltarse las confirmaciones o escapar del
alcance previsto.

Se consideran relevantes, entre otros:

- Ejecución de código o comandos sin pasar por el modo de confirmación.
- Evasión del alcance de archivos (`scope`) o del directorio de trabajo.
- Exposición de API keys, historial o tokens a terceros.
- Vulnerabilidades en el servidor de control remoto (por ejemplo, saltarse la
  autenticación por token o permitir acceso desde fuera de la red local).
- Inyección de comandos o rutas a través de la interfaz web remota.

## Buenas prácticas para usuarios

- No compartas tu archivo `~/.ghost_cli/config.json`: contiene tus API keys.
- Usa el **modo Confirmar** si no confías plenamente en el modelo o en la tarea.
- Activa el control remoto solo en redes Wi-Fi de confianza.
- No expongas el servidor remoto directamente a Internet; usa una VPN si lo
  necesitas fuera de casa.
- Mantén Python y las dependencias actualizadas.
- Revisa los comandos y acciones antes de aprobarlos.
