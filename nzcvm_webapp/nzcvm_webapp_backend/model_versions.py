"""Which model versions the app offers, and how it names and orders them."""

import re
from collections.abc import Iterable

# Selected when the page loads, wherever it is in the list.
DEFAULT_VERSION = "2p09"


def display_name(version: str) -> str:
    """Return the name to show for a version, such as "3.01 EP2020" for 3p01_EP2020.

    Parameters
    ----------
    version : str
        The name of the version's definition file, without its extension.

    Returns
    -------
    str
        The number with a point, then the rest with spaces and its own capitals.
    """
    number, *rest = version.split("_")
    return " ".join([number.replace("p", "."), *rest])


def in_list_order(versions: Iterable[str]) -> list[str]:
    """Put versions in the order of the page's list.

    Parameters
    ----------
    versions : Iterable[str]
        The versions, in any order.

    Returns
    -------
    list[str]
        The highest number first. Within a number, the plain version first and
        then the others in reverse alphabetical order, so that the newest
        tomography comes first.
    """

    def rank(version: str) -> tuple[int, int, bool]:
        number = re.match(r"(\d+)p(\d+)", version)
        major, minor = map(int, number.groups()) if number else (0, 0)
        return (-major, -minor, "_" in version)

    return sorted(sorted(versions, reverse=True), key=rank)


def missing_tomography(definition: dict, registry: dict) -> list[str]:
    """Return the tomography that a version needs and the data does not have.

    Parameters
    ----------
    definition : dict
        The version's definition.
    registry : dict
        The contents of nzcvm_registry.yaml.

    Returns
    -------
    list[str]
        The names that are missing. The engine cannot generate such a version.
    """
    available = {entry["name"] for entry in registry["tomography"]}
    needed = [entry["name"] for entry in definition["tomography"]]
    return [name for name in needed if name not in available]
