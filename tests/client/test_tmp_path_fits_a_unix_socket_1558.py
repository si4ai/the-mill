# -*- coding: utf-8 -*-
"""Card 1558: a desk socket under tmp_path must fit the 104 byte macOS limit, whatever TMPDIR is."""
from __future__ import annotations

import os

import pytest


@pytest.mark.skipif(os.name == "nt", reason="no unix sockets path limit on Windows")
def test_a_desk_socket_under_tmp_path_fits_the_macos_limit(tmp_path):
    sock = tmp_path / "session" / "a-long-desk-name.tw.sock"
    assert len(os.fsencode(str(sock))) < 104, str(sock)
