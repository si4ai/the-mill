# -*- coding: utf-8 -*-
from agent_coord.install import host_from_wall_url

from agent_coord.server.netbind import preferred_office_host


def test_host_from_wall_url_any_lan():
    assert host_from_wall_url("https://203.0.113.8/#session") == "203.0.113.8"
    assert host_from_wall_url("203.0.113.8") == "203.0.113.8"
    assert host_from_wall_url("https://office.local:443/") == "office.local"


def test_mill_join_accepts_localhost_and_lan():
    assert host_from_wall_url("127.0.0.1") == "127.0.0.1"
    assert host_from_wall_url("198.51.100.81") == "198.51.100.81"


def test_preferred_office_host_lan_or_localhost():
    h = preferred_office_host()
    assert h.startswith("192.168.1.") or h == "127.0.0.1"
