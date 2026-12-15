"""Remove account credentials and key material from records before they are stored."""

from typing import Final

from google.protobuf.message import Message

from signal_sqlite._proto import Backups_pb2 as proto

# Public keys (such as Contact.identityKey) and hashes are deliberately not listed.
SECRET_FIELDS: Final = frozenset(
    descriptor.fields_by_name[name].full_name
    for descriptor, names in (
        (proto.BackupInfo.DESCRIPTOR, ("mediaRootBackupKey",)),
        (proto.AccountData.DESCRIPTOR, ("profileKey", "svrPin")),
        (proto.AccountData.UsernameLink.DESCRIPTOR, ("entropy",)),
        (proto.AccountData.SubscriberData.DESCRIPTOR, ("subscriberId",)),
        (proto.AccountData.IAPSubscriberData.DESCRIPTOR, ("subscriberId", "purchaseToken")),
        (proto.Contact.DESCRIPTOR, ("profileKey",)),
        (proto.Group.DESCRIPTOR, ("masterKey",)),
        (proto.Group.GroupSnapshot.DESCRIPTOR, ("inviteLinkPassword",)),
        (proto.CallLink.DESCRIPTOR, ("rootKey", "adminKey")),
        (proto.GiftBadge.DESCRIPTOR, ("receiptCredentialPresentation",)),
        (proto.Sticker.DESCRIPTOR, ("packKey",)),
        (proto.StickerPack.DESCRIPTOR, ("packKey",)),
        (proto.FilePointer.LocatorInfo.DESCRIPTOR, ("key", "localKey")),
    )
    for name in names
)


def _clear_secrets(message: Message) -> bool:
    changed = False
    for field, value in message.ListFields():
        if field.full_name in SECRET_FIELDS:
            message.ClearField(field.name)
            changed = True
        elif field.message_type is not None:
            for child in value if field.is_repeated else (value,):
                changed |= _clear_secrets(child)
    return changed


def redact_secrets[T: Message](message: T) -> tuple[T, bool]:
    """Return a copy without SECRET_FIELDS, and whether anything was removed.

    The original is left intact because attachment export needs its keys. Unknown
    fields survive: they cannot be classified, and dropping them would lose data.
    """
    redacted = type(message)()
    redacted.CopyFrom(message)
    return redacted, _clear_secrets(redacted)
