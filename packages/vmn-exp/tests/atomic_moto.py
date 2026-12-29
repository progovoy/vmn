"""``moto.mock_aws`` with S3's conditional PUT decided in one step.

moto checks ``If-None-Match``/``If-Match`` and writes in two steps, so racing
writers can all find a key free and all win it. S3 lets exactly one win. Tests
that race writers take ``mock_aws`` from here.
"""
import contextlib
import threading
from unittest import mock

import moto
from moto.s3.responses import S3Response


@contextlib.contextmanager
def mock_aws():
    put_object, one_at_a_time = S3Response.put_object, threading.Lock()

    def atomic_put_object(self):
        with one_at_a_time:
            return put_object(self)

    with moto.mock_aws(), mock.patch.object(S3Response, "put_object", atomic_put_object):
        yield
