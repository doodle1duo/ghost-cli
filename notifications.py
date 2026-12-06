import os

try:
    from winotify import Notification
except Exception:
    Notification = None

try:
    from plyer import notification as plyer_notification
except Exception:
    plyer_notification = None


class Notifier:
    """Envía notificaciones nativas de Windows; devuelve False si no es posible."""

    def __init__(self, app_id: str = "Ghost App"):
        self.app_id = app_id

    @property
    def available(self) -> bool:
        return Notification is not None or plyer_notification is not None

    def notify(self, title: str, message: str) -> bool:
        if os.name != "nt":
            return False

        if Notification is not None:
            try:
                toast = Notification(
                    app_id=self.app_id,
                    title=title,
                    msg=message,
                    duration="short",
                )
                toast.show()
                return True
            except Exception:
                pass

        if plyer_notification is not None:
            try:
                plyer_notification.notify(
                    title=title,
                    message=message,
                    app_name=self.app_id,
                    timeout=5,
                )
                return True
            except Exception:
                pass

        return False
