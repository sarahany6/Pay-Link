"""Push observer."""

from app.modules.notifications.observers.channel import ChannelObserver


class PushObserver(ChannelObserver):
    channel = "Push"
