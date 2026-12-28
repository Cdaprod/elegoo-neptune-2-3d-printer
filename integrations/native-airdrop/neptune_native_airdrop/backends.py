"""Allowlisted link backends. Selection never starts or installs a transport."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Backend:
    name: str
    adapter: str
    usb_id: str
    unit: str


BACKENDS = {
    "owl": Backend("owl", "alfa", "0bda:0811", "neptune-awdl.service"),
    "rust-alfa": Backend("opendrop-rs", "alfa", "0bda:0811", "neptune-awdl-rust@alfa.service"),
    "rust-tplink": Backend(
        "opendrop-rs", "tplink", "2357:0120", "neptune-awdl-rust@tplink.service"
    ),
}


def backend(name="owl"):
    try:
        return BACKENDS[name]
    except KeyError as error:
        raise ValueError("Unknown native AirDrop backend") from error
