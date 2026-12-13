"""The talk key: who is holding it, and everything that must let it go.

Evaluated on the audio thread (active()), so a frozen window or a lost
key-release event cannot keep the operator on the air:

  window    the page repeats the press twice a second; HOLD_S without one ends it
  hotkey    the real key state is read 50 times a second, not its events
  latch     no repeats, so only the time limit and an explicit stop end it
  limit     longest single over, after which the key must be released
"""
import threading
import time

HOLD_S = 1.2


class TalkKey:
    def __init__(self, limit=lambda: 180, clock=time.monotonic):
        self._lock = threading.Lock()
        self._held = {}             # who -> deadline (None = no repeats expected)
        self._since = 0.0
        self._limit, self._clock = limit, clock
        self.limited = False        # over the limit; waits for a release
        self.reason = ''            # why the last over ended by itself

    def press(self, who, repeats=True):
        with self._lock:
            now = self._clock()
            if not self._held:
                self._since = now
                self.limited = False
                self.reason = ''
            self._held[who] = now + HOLD_S if repeats else None

    def refresh(self, who):
        """A repeat only extends a press that is still held: one that arrives
        late must not key the radio again."""
        with self._lock:
            if self._held.get(who) is not None:
                self._held[who] = self._clock() + HOLD_S
                return True
            return who in self._held

    def release(self, who=None):
        """Let go for one holder, or for everyone."""
        with self._lock:
            if who is None:
                self._held.clear()
            else:
                self._held.pop(who, None)
            if not self._held:
                self.limited = False

    def toggle(self, who):
        if self.held(who):
            self.release(who)
        else:
            self.press(who, repeats=False)

    def held(self, who):
        with self._lock:
            return who in self._held

    def active(self):
        with self._lock:
            now = self._clock()
            for who in [w for w, end in self._held.items() if end is not None and now > end]:
                del self._held[who]
                self.reason = 'The window stopped responding, so talk was released.'
            if not self._held:
                self.limited = False
                return False
            limit = self._limit()
            if limit and now - self._since > limit and not self.limited:
                self.limited = True
                self.reason = f'Talk stopped at the {int(limit)} second limit. Release the key to talk again.'
            return not self.limited

    def seconds(self):
        with self._lock:
            return self._clock() - self._since if self._held and not self.limited else 0.0
