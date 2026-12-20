"""Typed directional JSON unions and stateless PCM frame validation."""
import struct
from functools import reduce
from operator import or_
from typing import Annotated, Literal

from pydantic import Field, StrictBool, TypeAdapter, create_model

from app.models.contracts import (
    ID,
    Completed,
    Count,
    Date,
    Duration,
    Error,
    Kind,
    Prompt,
    Wire,
)


def body(name, **fields):
    return create_model(name, __base__=Wire, **{k: (v, ...) for k, v in fields.items()})


class Envelope(Wire):
    v: Literal[1]
    id: ID
    attempt: ID
    epoch: Count
    seq: Annotated[int, Field(ge=1, strict=True)]
    ack: Count


class Media(Wire):
    encoding: Literal["pcm16le"]
    channels: Literal[1]
    inputHz: Literal[16000]
    inputSamples: Literal[512]
    outputHz: Literal[24000]
    outputSamples: Literal[480]


class Telemetry(Wire):
    turnId: ID
    generation: Count
    audibleMs: Duration | None = None
    interruptMs: Duration | None = None
    bufferMs: Duration | None = None
    resumeMs: Duration | None = None


client_bodies = {
    "hello": body("HelloBody", ticket=str, clientId=ID),
    "speech.start": body("SpeechBody", streamId=Count, sampleIndex=Count),
    "mute": body("MuteBody", muted=StrictBool),
    "repeat": body("TurnControlBody", turnId=ID),
    "interrupt": body("InterruptBody", generation=Count, playedSamples=Count, source=Literal["speech", "manual"]),
    "playback.progress": body("PlaybackBody", generation=Count, playedSamples=Count, state=Literal["playing", "ended", "interrupted"]),
    "telemetry": Telemetry,
    "pong": body("NonceBody", nonce=str),
}
client_bodies.update({"speech.stop": client_bodies["speech.start"], "clarify": client_bodies["repeat"],
                      "skip": client_bodies["repeat"], "playback.end": client_bodies["playback.progress"]})
server_bodies = {
    "ready": body("ReadyBody", epoch=Count, serverNow=Date, deadlineAt=Date | None, lastSeq=Count,
                  activePrompt=Prompt | None, lastCommittedTurnId=ID | None, streamId=Count, media=Media),
    "question": body("QuestionBody", turnId=ID, text=str, kind=Kind),
    "audio.begin": body("AudioBody", turnId=ID, generation=Count),
    "audio.cancel": body("CancelBody", generation=Count, reason=str),
    "caption.partial": body("CaptionBody", segmentId=str, text=str),
    "answer.committed": body("CommittedBody", turnId=ID, promptTurnId=ID, segmentIds=list[str], text=str,
                             startMs=Count | None, endMs=Count | None),
    "time.warning": body("WarningBody", remainingS=Count, scope=Literal["topic", "session"]),
    "recover": body("RecoverBody", code=str, message=str, action=Literal["repeat", "replay", "device", "reconnect", "confirm_end", "rescreen"]),
    "ping": client_bodies["pong"], "draining": body("DrainingBody", retryAfterMs=Count),
    "error": Error, "completed": Completed,
}
server_bodies.update({"audio.end": server_bodies["audio.begin"], "caption.final": server_bodies["caption.partial"]})
server_bodies["answer.committed"] = create_model("CommittedBody", __base__=server_bodies["answer.committed"],
                                                truncated=(Literal[True] | None, None))


EventSeq = Annotated[int, Field(ge=1, strict=True)]


def events(direction, bodies):
    result = {}
    for kind, model in bodies.items():
        fields = {"type": (Literal[kind], ...), "body": (model, ...)}
        if kind == "answer.committed":
            fields["eventSeq"] = (EventSeq, ...)
        elif direction == "Server" and kind in ("question", "completed"):
            fields["eventSeq"] = (EventSeq | None, None)  # other durable events
        result[kind] = create_model(direction + kind.title().replace(".", ""), __base__=Envelope, **fields)
    return result


CLIENT_MODELS = events("Client", client_bodies)
SERVER_MODELS = events("Server", server_bodies)
ClientEvent = Annotated[reduce(or_, CLIENT_MODELS.values()), Field(discriminator="type")]
ServerEvent = Annotated[reduce(or_, SERVER_MODELS.values()), Field(discriminator="type")]
CLIENT = TypeAdapter(ClientEvent)
SERVER = TypeAdapter(ServerEvent)


SUBPROTOCOL = "interview.v1"
MAX_JSON_BYTES = 16384
PREFIX = 8
INPUT_BYTES, OUTPUT_BYTES = 1024, 960  # PCM payload per frame: 32 ms in, 20 ms out
CLOSE_DONE, CLOSE_POLICY, CLOSE_TOO_BIG, CLOSE_RESTART, CLOSE_BUSY = 1000, 1008, 1009, 1012, 1013


def pack_frame(identity: int, number: int, payload: bytes) -> bytes:
    return struct.pack("!II", identity, number) + payload


def parse_event(data: str, *, direction: str):
    if len(data.encode("utf-8")) > MAX_JSON_BYTES:
        raise ValueError("event exceeds 16 KiB")
    if direction not in {"client", "server"}:
        raise ValueError("unknown direction")
    return (CLIENT if direction == "client" else SERVER).validate_json(data)


def validate_frame(data: bytes, *, direction: str, identity: int, number: int, final=False):
    if direction not in {"input", "output"} or len(data) < 10:
        raise ValueError("invalid frame")
    stream, sequence = struct.unpack("!II", data[:PREFIX])
    size = len(data) - PREFIX
    expected = INPUT_BYTES if direction == "input" else OUTPUT_BYTES
    if stream != identity or sequence != number or size % 2:
        raise ValueError("stale identity, sequence or alignment")
    if size != expected and not (direction == "output" and final and 0 < size < expected):
        raise ValueError("invalid PCM length")
    return data[PREFIX:]
