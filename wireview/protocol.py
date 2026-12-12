"""Small local request protocol shared by the service and desktop clients."""
import json
import socket

SOCKET = "/run/wireview/control.sock"
MAX_REQUEST = 8192
MAX_REPLY = 4 << 20


def request(operation, socket_path=SOCKET, **fields):
    message = json.dumps({"op": operation, **fields}).encode() + b"\n"
    if len(message) > MAX_REQUEST:
        raise ValueError("Request is too large.")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        try:
            client.connect(socket_path)
        except (FileNotFoundError, ConnectionRefusedError) as error:
            raise OSError("The Wireview background service is not running. "
                          "Check systemctl status wireview.service.") from error
        except PermissionError as error:
            raise OSError("This account cannot access Wireview’s background service. "
                          "Check the desktop UID in /etc/wireview.conf.") from error
        client.sendall(message)
        with client.makefile("rb") as stream:
            response = stream.readline(MAX_REPLY + 1)
    if not response or len(response) > MAX_REPLY or not response.endswith(b"\n"):
        raise OSError("The service did not return a complete response.")
    reply = json.loads(response)
    if "error" in reply:
        raise OSError(reply["error"])
    return reply
