"""SMS observer."""

from app.modules.notifications.observers.channel import ChannelObserver


class SmsObserver(ChannelObserver):
    channel = "SMS"
