"""Pure safety rules, independent of Telegram."""

def flags(user):
    if getattr(user, 'min', False):
        return ()
    return tuple(label for attr, label in [('deleted','Deleted'),('fake','Fake'),('scam','Scam')]
                 if getattr(user, attr, False) is True)

def eligible(user, role, protected):
    return (getattr(user, 'id', None) is not None and user.id not in protected
            and role == 'ChannelParticipant' and bool(flags(user)))
