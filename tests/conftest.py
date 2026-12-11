import inspect

import pytest
from compas import geometry
from compas.datastructures import Mesh


def _signature(function):
    implementation = inspect.unwrap(function)
    # Supply the COMPAS types imported only under TYPE_CHECKING.
    namespace = {**vars(geometry), "Mesh": Mesh, **implementation.__globals__}
    return inspect.signature(implementation, globals=namespace, eval_str=True)


@pytest.fixture
def assert_plugin_signature():
    def check(plugin, pluggable):
        actual = _signature(plugin)
        expected = _signature(pluggable)
        assert tuple(actual.parameters) == tuple(expected.parameters), pluggable.__name__
        assert actual == expected, pluggable.__name__

    return check
