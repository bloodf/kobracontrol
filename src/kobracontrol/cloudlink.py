"""One MQTT session per Anycubic account, shared by every cloud printer (cloud.CloudConnection). Free of `orca`.

hass-anycubic_cloud keeps one broker session per account too (api/mqtt.py connect_mqtt: one client, clean session,
QoS 0, each printer's topics subscribed on it); the broker drops a session when another connects with the same client
id, so one per account is also what keeps several printers from knocking each other off.

  AccountLink    the session: opened by the first printer that needs it, closed (DISCONNECT) when the last one lets
                 go. Messages go to the printers whose topics they are on. A refused login (CONNACK 4/5) is not
                 tried again with the same token; other failures wait a growing, jittered delay before the next try,
                 however many printers ask.
  Channel        one printer's share of it: what kobra.Printer needs of an mqtt.Client.
  LinkedPrinter  kobra.Printer on a Channel instead of a session of its own.
"""

import random
import threading
import time

import kobra
import mqtt
from i18n import tr

RETRY_FIRST, RETRY_MAX = 2.0, 60.0
KEEPALIVE, TIMEOUT = 60, 8   # as kobra.Printer's session
# "+": the part before "public" names the sender (printer, web, slicer), as Anycubic Slicer Next's Workbench subscribes.
PUBLIC_TOPIC = "anycubic/anycubicCloud/v1/+/public/%s/%s/#"


def _topic_matches(pattern, topic):
    """MQTT 3.1.1 section 4.7: "+" is exactly one level, a last "#" any number of them, none included."""
    want, have = pattern.split("/"), topic.split("/")
    if want[-1] == "#":
        want = want[:-1]
        have = have[:len(want)]
    return len(want) == len(have) and all(w in ("+", h) for w, h in zip(want, have))


class Channel:
    def __init__(self, link, client, on_message):
        self.link, self.client, self.on_message = link, client, on_message
        self.on_close = None
        self.topics = ()
        self._open = True

    @property
    def connected(self):
        return self._open and self.client.connected

    last_rx = property(lambda self: self.client.last_rx)
    peer_cert = property(lambda self: self.client.peer_cert)

    def subscribe(self, topic, timeout=None):
        """Routed from before the SUBACK: a report the broker sends right after it is not lost. A printer that lets go
        while others keep the session unsubscribes its topics (AccountLink._detach)."""
        with self.link._lock:   # recorded before SUBSCRIBE goes out: AccountLink._detach sees it (UNSUBSCRIBE race)
            self.topics = self.topics + (topic,)
        self.client.subscribe(topic, timeout)   # left recorded on failure: a late SUBACK's topic is unsubscribed on detach

    def publish(self, topic, payload):
        if not self._open:
            raise mqtt.MqttError(tr("not connected"))
        self.client.publish(topic, payload)

    def close(self):
        self.link._detach(self)

    def wants(self, topic):
        return self._open and any(_topic_matches(t, topic) for t in self.topics)

    def _ended(self, reason):
        self._open = False
        if self.on_close:
            self.on_close(reason)


class AccountLink:
    """login() -> (client_id, username, password) of the account's current token; tls() -> ssl.SSLContext or None."""

    def __init__(self, login, host, port, tls, log=print, client=mqtt.Client, clock=time.monotonic, jitter=random.random):
        self.login, self.host, self.port, self.tls, self.log = login, host, port, tls, log
        self._client_factory, self.clock, self.jitter = client, clock, jitter
        self._lock, self._dial = threading.Lock(), threading.Lock()
        self._client, self._id, self._channels = None, "", []
        self._delay, self._not_before, self._error = RETRY_FIRST, 0.0, None
        self._refused = None   # the client id (made from the token) of a login the broker refused: never sent again

    @property
    def connected(self):
        client = self._client
        return bool(client and client.connected)

    def attach(self, on_message):
        """A channel on the account's session, opening it when there is none or it was opened with another token (a
        renewal, another account). MqttError when it can't be opened. One dial at a time (_dial); _lock only guards
        the state, never the network."""
        with self._dial:
            with self._lock:
                gated = self.clock() < self._not_before
            if gated:
                raise self._again()
            login = self.login()
            with self._lock:
                client = self._client
            if client is None or not client.connected or self._id != login[0]:
                client = self._connect(login)
                with self._lock:
                    old, self._client, self._id = self._client, client, login[0]
                if old is not None:
                    old.close()   # its channels hear it closed and reconnect onto this session
            channel = Channel(self, client, on_message)
            with self._lock:
                self._channels.append(channel)
            return channel

    def reset(self):
        """A new sign-in or the user's Retry: the next attach dials at once, a refused login included."""
        with self._lock:
            self._delay, self._not_before, self._refused = RETRY_FIRST, 0.0, None

    def _again(self):
        """The last failure again, as a new exception (one object raised on several threads would share a traceback)."""
        return type(self._error)(str(self._error), self._error.code)

    def _connect(self, login):
        client_id, username, password = login
        if client_id == self._refused:
            raise self._again()
        client = self._client_factory(self.host, self.port, client_id, username=username, password=password,
                                      ssl_context=self.tls(), keepalive=KEEPALIVE, timeout=TIMEOUT, on_message=self._route)
        client.on_close = lambda reason: self._closed(client, reason)
        try:
            client.connect()
        except mqtt.MqttAuthError as e:
            with self._lock:
                self._refused, self._error = client_id, e
            self.log("kobracontrol: Anycubic Cloud refused the MQTT login (code %s); not trying it again" % e.code)
            raise
        except mqtt.MqttError as e:
            with self._lock:
                self._error, self._not_before = e, self.clock() + self._delay * (0.8 + 0.2 * self.jitter())
                self._delay = min(self._delay * 2, RETRY_MAX)
            raise
        with self._lock:
            self._delay, self._not_before, self._refused = RETRY_FIRST, 0.0, None
        return client

    def _route(self, topic, payload):
        with self._lock:
            channels = [c for c in self._channels if c.wants(topic)]
        for channel in channels:
            channel.on_message(topic, payload)

    def _closed(self, client, reason):
        with self._lock:
            gone = [c for c in self._channels if c.client is client]
            self._channels = [c for c in self._channels if c.client is not client]
            if self._client is client:
                self._client = None
        for channel in gone:
            channel._ended(reason)

    def _detach(self, channel):
        with self._lock:
            channel._open = False
            if channel in self._channels:
                self._channels.remove(channel)
            others = [c for c in self._channels if c.client is channel.client]
            last = channel.client is self._client and not others
            if last:
                self._client = None
            gone = [t for t in channel.topics if not any(t in c.topics for c in others)]
        if last:
            channel.client.close()   # the account's last printer let go: DISCONNECT, reader joined
            return
        try:
            for topic in gone if channel.client.connected else ():   # the others keep the session: stop this printer's traffic
                channel.client.unsubscribe(topic)
            # a printer that subscribed the same topic meanwhile: its SUBSCRIBE may have gone before the UNSUBSCRIBE
            # (one that records the topic after this look sends it after); subscribe it again
            with self._lock:
                again = [t for t in gone if any(t in c.topics for c in self._channels if c.client is channel.client)]
            for topic in again:
                channel.client.subscribe(topic)
        except (mqtt.MqttError, OSError) as e:   # the session is ending anyway; its loss is handled there
            self.log("kobracontrol: Anycubic Cloud unsubscribe not sent (%s)" % e)


class LinkedPrinter(kobra.Printer):
    """kobra.Printer whose MQTT is a channel on the account's shared session (link)."""

    def __init__(self, creds, link, **kwargs):
        super().__init__(creds, **kwargs)
        self.link = link

    def _open_session(self):
        self.close()
        c, channel = self.creds, None
        try:
            channel = self.link.attach(self._on_message)
            channel.on_close = lambda reason: self._closed(channel, reason)
            channel.subscribe(PUBLIC_TOPIC % (c.mode_id, c.device_id))
        except mqtt.MqttError as e:
            if channel:
                channel.close()
            raise kobra.KobraError(tr("MQTT %s:%d: %s") % (self.link.host, self.link.port, e), code=e.code) from None
        self._client = channel


def shared(account, host, port, tls, log=print):
    """The account's link to broker host:port, made on first use."""
    with account._lock:
        link = account.links.get((host, port))
        if link is None:
            link = account.links[(host, port)] = AccountLink(account.mqtt_login, host, port, tls, log)
        return link
