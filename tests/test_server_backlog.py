"""The application server must accept a page's burst of connections."""

from __future__ import annotations

import socket

import pytest

from token_tracker import server, widget


def test_server_queues_a_burst_of_connections_it_has_not_accepted_yet():
    httpd = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    clients = []
    try:
        for _ in range(40):  # nothing accepts these: the default queue of 5 refuses the rest on Windows
            client = socket.create_connection(httpd.server_address, timeout=5)
            clients.append(client)
    finally:
        for client in clients:
            client.close()
        httpd.server_close()
    assert len(clients) == 40


def test_widget_server_uses_the_same_queue():
    assert widget._ExclusiveHTTPServer.request_queue_size == server.ThreadingHTTPServer.request_queue_size == 128


def test_a_second_server_cannot_share_the_port():
    first = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    address = first.server_address
    try:
        with pytest.raises(OSError):
            server.ThreadingHTTPServer(address, server.Handler).server_close()
    finally:
        first.server_close()


def test_the_port_is_free_again_after_a_normal_stop():
    first = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    address = first.server_address
    client = socket.create_connection(address, timeout=5)
    first.get_request()[0].close()
    client.close()
    first.server_close()
    second = server.ThreadingHTTPServer(address, server.Handler)
    try:
        assert second.server_address == address
        socket.create_connection(address, timeout=5).close()
    finally:
        second.server_close()


@pytest.mark.parametrize("make", [server.ThreadingHTTPServer, widget._ExclusiveHTTPServer])
def test_opening_a_server_never_looks_up_the_machine_name(make, monkeypatch):
    """The standard library asks for the name of 127.0.0.1, which takes 35 s on some Macs."""
    def lookup(*_args):
        raise AssertionError("name lookup while binding")

    monkeypatch.setattr(server.socket, "getfqdn", lookup)
    opened = make(("127.0.0.1", 0), server.Handler)
    try:
        assert (opened.server_name, opened.server_port) == opened.server_address
        assert opened.server_port > 0
    finally:
        opened.server_close()
