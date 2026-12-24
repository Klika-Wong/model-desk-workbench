"""Windows IOCP loop for the desktop HTTP server's accepted TCP sockets."""
import asyncio
from asyncio.windows_events import IocpProactor
import socket


class _AcceptedSocket(socket.socket):
    def shutdown(self, how):
        try:
            super().shutdown(how)
        except ConnectionResetError as error:
            # The peer has already reset this connection. Let asyncio finish
            # close() and detach it from the server in _call_connection_lost.
            if how != socket.SHUT_RDWR or error.winerror != 10054:
                raise


class _DesktopProactor(IocpProactor):
    def _get_accept_socket(self, family):
        sock = _AcceptedSocket(family)
        sock.setblocking(False)
        return sock


def create_loop():
    return asyncio.ProactorEventLoop(_DesktopProactor())
