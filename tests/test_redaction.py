import json

import pytest
from conftest import TEST_ATTACHMENT_DATA, TEST_UNKNOWN_FRAME

from signal_sqlite import constants as c
from signal_sqlite._proto import Backups_pb2 as proto
from signal_sqlite.redaction import SECRET_FIELDS, redact_secrets

TEST_PIN = "synthetic-pin-8264"
TEST_SECRET = b"synthetic-secret-key-material-32"
TEST_IDENTITY_KEY = b"synthetic-public-identity"
QUERY_FRAMES = "SELECT raw_protobuf, decoded_json FROM frames ORDER BY id"
QUERY_MESSAGE_JSON = "SELECT decoded_json FROM messages"
SECRET_NAME_MARKERS = ("key", "pin", "password", "entropy", "token", "secret", "credential")
REVIEWED_NON_SECRETS = {
    "signalbackups.Contact.identityKey",
    "signalbackups.Contact.keyTransparencyData",
    "signalbackups.FilePointer.LocatorInfo.transitCdnKey",
    "signalbackups.PaymentNotification.TransactionDetails.MobileCoinTxoIdentification.publicKey",
    "signalbackups.PaymentNotification.TransactionDetails.MobileCoinTxoIdentification.keyImages",
}


def _descriptors(messages):
    for message in messages:
        yield message
        yield from _descriptors(message.nested_types)


def _add_secrets(backup):
    backup.header.mediaRootBackupKey = TEST_SECRET
    account = backup.frames[0].account
    account.svrPin = TEST_PIN
    account.profileKey = TEST_SECRET
    contact = backup.frames[2].recipient.contact
    contact.profileKey = TEST_SECRET
    contact.identityKey = TEST_IDENTITY_KEY
    backup.frames[-1].chatItem.revisions[0].standardMessage.attachments.add(
        pointer=proto.FilePointer(locatorInfo=proto.FilePointer.LocatorInfo(key=TEST_SECRET))
    )
    backup.rewrite()


def test_secrets_are_absent_from_the_export_by_default(backup, invoke_extract, query_database):
    _add_secrets(backup)
    result = invoke_extract(backup)
    assert result.exit_code == 0, result.output
    database = (backup.output / c.DATABASE_NAME).read_bytes()
    assert TEST_PIN.encode() not in database
    assert TEST_SECRET not in database
    rows = query_database(backup, QUERY_FRAMES)
    decoded = [row[1] for row in rows] + [
        row[0] for row in query_database(backup, QUERY_MESSAGE_JSON)
    ]
    assert not any(name in text for text in decoded for name in ('"localKey"', '"key"'))
    frames = [proto.Frame.FromString(row[0]) for row in rows[1:]]
    assert frames[0].account.givenName == "Local User"
    assert frames[2].recipient.contact.identityKey == TEST_IDENTITY_KEY
    assert rows[-1][0] == TEST_UNKNOWN_FRAME
    exported = next((backup.output / c.ATTACHMENTS_NAME).iterdir())
    assert exported.read_bytes() == TEST_ATTACHMENT_DATA
    manifest = json.loads((backup.output / c.MANIFEST_NAME).read_text())
    assert manifest[c.JSON_KEY_INCLUDE_SECRETS] is False


def test_secrets_are_kept_on_request(backup, invoke_extract, query_database):
    _add_secrets(backup)
    result = invoke_extract(backup, c.OPTION_INCLUDE_SECRETS)
    assert result.exit_code == 0, result.output
    assert [row[0] for row in query_database(backup, QUERY_FRAMES)] == backup.raw_records
    manifest = json.loads((backup.output / c.MANIFEST_NAME).read_text())
    assert manifest[c.JSON_KEY_INCLUDE_SECRETS] is True


def test_redaction_keeps_unknown_fields_and_the_original():
    raw = proto.AccountData(givenName="Local", svrPin=TEST_PIN).SerializeToString()
    message = proto.AccountData.FromString(raw + TEST_UNKNOWN_FRAME)
    redacted, changed = redact_secrets(message)
    assert changed
    assert message.svrPin == TEST_PIN
    assert not redacted.svrPin
    assert TEST_UNKNOWN_FRAME in redacted.SerializeToString()


def test_every_secret_looking_schema_field_is_classified():
    """Fail when a schema update adds a key-like field nobody has reviewed."""
    text_types = {
        proto.AccountData.DESCRIPTOR.fields_by_name[n].type for n in ("svrPin", "profileKey")
    }
    candidates = {
        field.full_name
        for message in _descriptors(proto.DESCRIPTOR.message_types_by_name.values())
        for field in message.fields
        if field.type in text_types
        and any(marker in field.name.lower() for marker in SECRET_NAME_MARKERS)
    }
    assert candidates - SECRET_FIELDS == REVIEWED_NON_SECRETS


@pytest.mark.parametrize("name", sorted(SECRET_FIELDS))
def test_secret_fields_are_bytes_or_strings(name):
    message, _, field = name.rpartition(".")
    descriptor = proto.DESCRIPTOR.pool.FindMessageTypeByName(message)
    assert descriptor.fields_by_name[field].message_type is None
