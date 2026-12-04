"""Closed registry of reviewed procedural generators.

Adding a generator is a reviewed source change: a module with ``OP``, ``ROLES``,
``LAYER``, ``PARAMS``, ``check``, ``footprint_mm`` and ``generate``. Nothing is
registered at runtime and no model or request can name a handler outside this
table. Every generator emits only existing MSL V2 operations.
"""
import importlib
from pathlib import Path

from .core import GeneratorRejected, json_schema, require

RECIPE_VERSION = '2.0.0'
# The closed allowlist. A name outside this tuple can never be loaded, whatever a
# request, recipe or model says. A listed module that is not present is skipped.
_NAMES = ('megacity', 'facade', 'interior', 'transport', 'terrain', 'vegetation', 'planet', 'spacecraft',
          'machinery', 'character', 'water')
_MODULES = tuple(importlib.import_module('.' + name, __name__) for name in _NAMES
                 if Path(__file__).with_name(name + '.py').is_file())
GENERATORS = {module.OP: module for module in _MODULES}


def validate_recipe(data):
    """Typed-recipe validator for the asset library (kind 'generator', profile typed-recipe/2)."""
    if type(data) is not dict or set(data) != {'op', 'version'} or type(data['op']) is not str \
            or data['op'] not in GENERATORS or data['version'] != RECIPE_VERSION:
        raise ValueError('unsupported generator recipe')
    return data


validate_recipe.VERSION = 'generator-recipe/' + RECIPE_VERSION


def recipe(op):
    require(op in GENERATORS, 'GENERATOR_NOT_ENABLED', str(op))
    return {'op': op, 'version': RECIPE_VERSION}


def capabilities():
    """What a planner may request. Publication only: the code above is the authority."""
    return {'schema': 'musitu.studio.generator-capabilities.v2', 'recipe_version': RECIPE_VERSION,
            'generators': {op: {'material_roles': list(module.ROLES), 'layer': module.LAYER,
                                'lods': ['impostor', 'proxy', 'detail'], 'params': json_schema(module.PARAMS)}
                           for op, module in sorted(GENERATORS.items())},
            'emits': ['group.v1', 'box.v1', 'cylinder.v1', 'sphere.v1', 'plane.v1', 'torus.v1', 'grid_instances.v1'],
            'execution_authorized': False, 'commercial_approved': False}


__all__ = ['GENERATORS', 'GeneratorRejected', 'RECIPE_VERSION', 'capabilities', 'recipe', 'validate_recipe']
