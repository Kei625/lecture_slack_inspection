"""テストが手元の AWS 設定（.envrc の AWS_PROFILE など）を拾わないことを確かめる。"""
import os

import boto3


def test_aws_profile_is_not_inherited():
    assert "AWS_PROFILE" not in os.environ
    assert "AWS_DEFAULT_PROFILE" not in os.environ


def test_boto3_uses_dummy_credentials():
    creds = boto3.session.Session().get_credentials()
    assert creds is not None
    assert creds.access_key == "testing"
    assert creds.token is None
