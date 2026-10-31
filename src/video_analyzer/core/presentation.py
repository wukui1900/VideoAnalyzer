"""UI-independent request ownership. Only the latest result may be presented."""
from dataclasses import dataclass


@dataclass(frozen=True)
class RequestContext:
    generation: int
    channel: str
    revision: int


class PresentationController:
    def __init__(self):
        self.generation = 0
        self._revisions: dict[str, int] = {}

    def issue(self, channel: str) -> RequestContext:
        self._revisions[channel] = self._revisions.get(channel, 0) + 1
        return RequestContext(self.generation, channel, self._revisions[channel])

    def accepts(self, request: RequestContext) -> bool:
        return (request.generation == self.generation
                and self._revisions.get(request.channel) == request.revision)

    def reset(self):
        self.generation += 1
        self._revisions.clear()
