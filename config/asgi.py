import os

from django.core.asgi import get_asgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django_application = get_asgi_application()

# Realtime collaboration (socket.io at /socket.io/) beside the Django routes.
import socketio  # noqa: E402

from apps.collaboration.realtime import sio  # noqa: E402

application = socketio.ASGIApp(sio, other_asgi_app=django_application, socketio_path="socket.io")
