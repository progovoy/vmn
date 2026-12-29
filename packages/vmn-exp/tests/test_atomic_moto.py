"""The tests' S3 (``atomic_moto``) decides a conditional PUT in one step, as S3 does."""
import threading

import boto3
import pytest
from botocore.exceptions import ClientError
from moto.s3.models import S3Backend
from s3_helpers import BUCKET, mocked_bucket


@pytest.fixture
def s3(monkeypatch):
    with mocked_bucket(monkeypatch):
        yield boto3.client("s3")


def test_a_writer_arriving_between_the_check_and_the_write_is_refused(s3, monkeypatch):
    outcomes, late, write = {}, [], S3Backend.put_object

    def put(name):
        try:
            s3.put_object(Bucket=BUCKET, Key="claim", Body=name.encode(), IfNoneMatch="*")
            outcomes[name] = "won"
        except ClientError as e:
            outcomes[name] = e.response["Error"]["Code"]

    def write_after_a_late_writer(*args, **kwargs):
        if not late:  # the first writer: it found the key free, and has not written it
            late.append(threading.Thread(target=put, args=("late",)))
            late[0].start()
            late[0].join(timeout=0.5)  # moto alone lets it finish here
        return write(*args, **kwargs)

    monkeypatch.setattr(S3Backend, "put_object", write_after_a_late_writer)
    put("first")
    late[0].join()

    assert outcomes == {"first": "won", "late": "PreconditionFailed"}
    assert s3.get_object(Bucket=BUCKET, Key="claim")["Body"].read() == b"first"
