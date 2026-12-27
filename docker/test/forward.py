"""Forward 127.0.0.1:5433 to 127.0.0.1:5432 inside the test container.

The container shares the network of the compose database, which listens on 5432 there, while the
code's fixed DSN uses 5433 (the port the compose file publishes on the host).
"""

import socket
import threading


def pipe(source: socket.socket, target: socket.socket) -> None:
    try:
        while data := source.recv(65536):
            target.sendall(data)
    except OSError:
        pass
    finally:
        source.close()
        target.close()


server = socket.create_server(("127.0.0.1", 5433))
while True:
    client, _ = server.accept()
    upstream = socket.create_connection(("127.0.0.1", 5432))
    for a, b in ((client, upstream), (upstream, client)):
        threading.Thread(target=pipe, args=(a, b), daemon=True).start()
