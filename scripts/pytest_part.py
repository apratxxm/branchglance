"""Pytest plugin: run one part of the collected tests, so a long test file can be shared between processes.

`-p scripts.pytest_part --part 2/4` keeps every fourth test, starting at the second. The parts of one
file never overlap and leave nothing out. A part with no tests makes pytest exit 5, a failure.
"""


def pytest_addoption(parser):
    parser.addoption("--part", default="1/1", metavar="N/COUNT")


def pytest_collection_modifyitems(config, items):
    number, count = (int(piece) for piece in config.getoption("--part").split("/"))
    if not 1 <= number <= count:
        raise ValueError("--part needs a form like 1/4")
    config.hook.pytest_deselected(items=[item for index, item in enumerate(items) if index % count != number - 1])
    items[:] = items[number - 1::count]
