"""Explainable, tenant-safe discovery and dependency resolution for the asset library.

Everything here is ADVISORY and read-only. A ranking never approves, selects,
qualifies or dispatches anything: every answer says ``advisory: True``,
``execution_authorized: False`` and ``commercial_approved: False``. Nothing
here writes to the library, contacts a provider or runs a renderer.

Tenant safety comes from the library handle: it is bound to one tenant at
construction and every read below goes through its tenant-predicated SQL or
``get``/``status``. A foreign asset id is indistinguishable from a missing one.

Scores are integers (no floats anywhere). Each component carries a fixed
reason string, and ties are broken by asset id, so a result is a pure function
of the query and the library state.

Exclusion precedence (the first rule that fires is the one reason reported):
INTEGRITY_FAILURE, KIND_MISMATCH, REVOKED, QUARANTINED, DEPENDENCY_*,
UNRESOLVABLE, LICENSE_MISMATCH, NO_TAG_MATCH, GENERATOR_MISMATCH,
MISSING_CAPABILITY, BUDGET_UNVERIFIABLE, OVER_BUDGET.

Resource numbers for generators are measured, not guessed: a dry ``Builder``
run of the generator's own typed ``generate`` with its default parameters
(``BENCHMARK_PARAMS`` on the module, else the reviewed ``benchmark_suite``
scenario for that operation). A generator with neither has no usable default
parameters: that is stated in the component reason, and a query that sets a
budget excludes it as BUDGET_UNVERIFIABLE (fail closed) rather than guessing.
"""
import copy
import heapq
import re

from . import generators
from .generators.core import LODS, Builder
from .library import AssetLibrary
from .registry import LICENSE, OPS, TOKEN, valid_id
from ..msl_v2.normalize import digest

SCHEMA = 'musitu.studio.discovery.v1'
DEPENDENCY_SCHEMA = 'musitu.studio.discovery-dependencies.v1'
QUERY_KINDS = ('generator', 'material', 'model')
OFFLINE_STATUSES = ('OFFLINE_FIXTURE_ONLY', 'OFFLINE_RECIPE_QUALIFIED')
MAX_TAGS = 8
MAX_LIMIT = 50
DEFAULT_LIMIT = 10
MAX_BUDGET = 10_000_000
BUDGET_KEYS = {'max_triangles': 'triangles', 'max_instances': 'instances', 'max_nodes': 'nodes'}
LICENSE_ID = re.compile(r'[A-Za-z0-9.+_-]{1,128}')
GENERATOR_NAME = re.compile(r'[a-z][a-z0-9_]{0,47}\.v[0-9]{1,3}')
_TOP_KEYS = frozenset(('kind', 'tags', 'generator', 'capabilities', 'budget', 'license', 'limit'))


class DiscoveryRejected(ValueError):
    """Fail-closed refusal with a stable code."""

    def __init__(self, code, detail=''):
        super().__init__(code + (': ' + detail[:120] if detail else ''))
        self.code = code


def _require(ok, code, detail=''):
    if not ok:
        raise DiscoveryRejected(code, detail)


def _is_int(value):
    return type(value) is int


def _token_list(value, code, limit, what):
    _require(type(value) is list and len(value) <= limit, code, what + ' must be a short list')
    _require(all(type(x) is str and TOKEN.fullmatch(x) for x in value), code, what + ' must be lower-case tokens')
    _require(len(set(value)) == len(value), code, 'duplicate ' + what)
    return sorted(value)


# --------------------------------------------------------------------------- query

def validate_query(query):
    """Strictly validate and normalise a discovery query. Returns a new closed dict."""
    _require(type(query) is dict, 'QUERY_NOT_OBJECT', 'query must be an object')
    for key in query:
        _require(type(key) is str and key in _TOP_KEYS, 'QUERY_UNKNOWN_KEY', str(key)[:40])
    _require('kind' in query, 'QUERY_MISSING_KEY', 'kind')
    kind = query['kind']
    _require(type(kind) is str and kind in QUERY_KINDS, 'QUERY_KIND', 'kind must be generator, material or model')
    out = {'kind': kind}
    out['tags'] = _token_list(query.get('tags', []), 'QUERY_TAGS', MAX_TAGS, 'tags')
    limit = query.get('limit', DEFAULT_LIMIT)
    _require(_is_int(limit) and 1 <= limit <= MAX_LIMIT, 'QUERY_LIMIT', 'limit must be an integer in 1..50')
    out['limit'] = limit
    if 'generator' in query:
        _require(kind == 'generator', 'QUERY_FIELD_KIND', 'generator applies to kind generator only')
        name = query['generator']
        _require(type(name) is str and GENERATOR_NAME.fullmatch(name), 'QUERY_GENERATOR', 'operation name shape')
        _require(name in generators.GENERATORS or name in OPS, 'QUERY_GENERATOR_UNKNOWN', 'not a reviewed operation')
        out['generator'] = name
    if 'capabilities' in query:
        _require(kind == 'generator', 'QUERY_FIELD_KIND', 'capabilities apply to kind generator only')
        out['capabilities'] = _capabilities(query['capabilities'])
    if 'budget' in query:
        _require(kind == 'generator', 'QUERY_FIELD_KIND', 'budget applies to kind generator only')
        out['budget'] = _budget(query['budget'])
    if 'license' in query:
        out['license'] = _license(query['license'])
    return out


def _capabilities(value):
    _require(type(value) is dict and value, 'QUERY_CAPABILITIES', 'capabilities must be a non-empty object')
    for key in value:
        _require(type(key) is str and key in ('lod', 'layer', 'material_roles'), 'QUERY_CAPABILITIES',
                 'unknown capability ' + str(key)[:40])
    out = {}
    if 'lod' in value:
        _require(type(value['lod']) is str and value['lod'] in LODS, 'QUERY_CAPABILITIES', 'lod')
        out['lod'] = value['lod']
    if 'layer' in value:
        _require(type(value['layer']) is str and TOKEN.fullmatch(value['layer']), 'QUERY_CAPABILITIES', 'layer')
        out['layer'] = value['layer']
    if 'material_roles' in value:
        out['material_roles'] = _token_list(value['material_roles'], 'QUERY_CAPABILITIES', 8, 'material_roles')
        _require(out['material_roles'], 'QUERY_CAPABILITIES', 'material_roles must not be empty')
    return out


def _budget(value):
    _require(type(value) is dict, 'QUERY_BUDGET', 'budget must be an object')
    for key in value:
        _require(type(key) is str and (key in BUDGET_KEYS or key == 'lod'), 'QUERY_BUDGET', 'unknown key ' + str(key)[:40])
    _require(any(key in value for key in BUDGET_KEYS), 'QUERY_BUDGET', 'at least one max_* limit is required')
    out = {}
    for key in BUDGET_KEYS:
        if key in value:
            _require(_is_int(value[key]) and 1 <= value[key] <= MAX_BUDGET, 'QUERY_BUDGET', key + ' out of range')
            out[key] = value[key]
    lod = value.get('lod', 'detail')
    _require(type(lod) is str and lod in LODS, 'QUERY_BUDGET', 'lod')
    out['lod'] = lod
    return out


def _license(value):
    _require(type(value) is dict and value, 'QUERY_LICENSE', 'license must be a non-empty object')
    for key in value:
        _require(type(key) is str and key in ('commercial_use', 'license_id'), 'QUERY_LICENSE', 'unknown key ' + str(key)[:40])
    out = {}
    if 'commercial_use' in value:
        _require(type(value['commercial_use']) is bool, 'QUERY_LICENSE', 'commercial_use must be a boolean')
        out['commercial_use'] = value['commercial_use']
    if 'license_id' in value:
        _require(type(value['license_id']) is str and LICENSE_ID.fullmatch(value['license_id']), 'QUERY_LICENSE', 'license_id')
        out['license_id'] = value['license_id']
    return out


# --------------------------------------------------------------------------- resources

_MEASURE_CACHE = {}


def _default_params(op, module):
    """(params, seed, source) of the reviewed typical parameters for an operation, or (None, None, None)."""
    params = getattr(module, 'BENCHMARK_PARAMS', None)
    if params is not None:
        return params, getattr(module, 'BENCHMARK_SEED', 2099), 'module.BENCHMARK_PARAMS'
    try:
        from . import benchmark_suite
        for spec in benchmark_suite.SCENARIOS.values():
            if spec[1] == op and spec[2] is not None:
                return spec[2], spec[5], 'benchmark_suite.SCENARIOS'
    except Exception:  # a sibling module that is absent or broken must not break discovery
        return None, None, None
    return None, None, None


def measure(op, lod):
    """Real dry-build costs of ``op`` at ``lod`` with its default parameters, or None.

    Costs can depend on the seed for some generators, so the seed of the reviewed
    scenario is used and reported. Returns ``{'lod','nodes','instances','triangles','seed',
    'params_source'}`` (all ints/strings) or None when the operation is not a reviewed generator or has
    no usable default parameters.
    """
    key = (op, lod)
    if key not in _MEASURE_CACHE:
        _MEASURE_CACHE[key] = _measure(op, lod)
    result = _MEASURE_CACHE[key]
    return None if result is None else dict(result)


def _measure(op, lod):
    module = generators.GENERATORS.get(op)
    if module is None:
        return None
    params, seed, source = _default_params(op, module)
    if params is None:
        return None
    try:
        build = Builder(instance_id='discovery', seed=seed, lod=lod, materials={r: 'M_' + r for r in module.ROLES},
                        origin_mm=(0, 0, 0))
        module.generate(build, module.check(copy.deepcopy(params)))
    except ValueError:
        return None
    return {'lod': lod, 'nodes': build.cost['nodes'], 'instances': build.cost['instances'],
            'triangles': build.cost['triangles'], 'seed': seed, 'params_source': source}


# --------------------------------------------------------------------------- ranking

_REASONS = {
    ('TAG_OVERLAP', 'matched'): 'wanted tags present on the asset, 100 per tag',
    ('TAG_OVERLAP', 'none_wanted'): 'no tags requested',
    ('GENERATOR_MATCH', 'matched'): 'operation name equals the requested operation',
    ('GENERATOR_MATCH', 'not_requested'): 'no operation requested',
    ('CAPABILITY_MATCH', 'matched'): 'requested capabilities are published by the generator, 50 each',
    ('CAPABILITY_MATCH', 'not_requested'): 'no capabilities requested',
    ('QUALIFICATION_STATUS', 'OFFLINE_RECIPE_QUALIFIED'): 'typed recipe qualified offline (fixture scope only)',
    ('QUALIFICATION_STATUS', 'OFFLINE_FIXTURE_ONLY'): 'legacy synthetic fixture (fixture scope only)',
    ('RESOURCE_HEADROOM', 'scored'): 'measured dry-build cost against the budget, headroom 0..100',
    ('RESOURCE_HEADROOM', 'no_budget'): 'no budget requested, resource headroom not scored',
    ('RESOURCE_HEADROOM', 'not_applicable'): 'resource budgets apply to generators only',
    ('LICENSE_FIT', 'satisfied'): 'recorded licence satisfies the requested licence requirement',
    ('LICENSE_FIT', 'no_requirement'): 'no licence requirement requested',
}
_NO_DEFAULT_REASON = 'no usable default parameters, resource use unmeasured'
_EXCLUSION_DETAILS = {
    'INTEGRITY_FAILURE': 'record failed its integrity check',
    'KIND_MISMATCH': 'asset kind differs from the requested kind',
    'REVOKED': 'asset is revoked',
    'QUARANTINED': 'asset is quarantined, not qualified for offline use',
    'DEPENDENCY_MISSING': 'a dependency is missing',
    'DEPENDENCY_REVOKED': 'a dependency is revoked',
    'DEPENDENCY_QUARANTINED': 'a dependency is quarantined',
    'DEPENDENCY_INVALID': 'dependency closure is cyclic, tampered or exceeds its bounds',
    'UNRESOLVABLE': 'asset failed independent re-validation',
    'LICENSE_MISMATCH': 'recorded licence does not satisfy the licence requirement',
    'NO_TAG_MATCH': 'asset carries none of the wanted tags',
    'GENERATOR_MISMATCH': 'asset is a different generator operation',
    'MISSING_CAPABILITY': 'generator does not publish a requested capability',
    'BUDGET_UNVERIFIABLE': 'no measurable default parameters, budget cannot be verified',
    'OVER_BUDGET': 'measured default cost exceeds the budget',
}
_DEPENDENCY_CODES = {'ASSET_NOT_FOUND': 'DEPENDENCY_MISSING', 'DEPENDENCY_MISSING': 'DEPENDENCY_MISSING',
                     'DEPENDENCY_REVOKED': 'DEPENDENCY_REVOKED', 'DEPENDENCY_QUARANTINED': 'DEPENDENCY_QUARANTINED'}


def _check_library(library):
    _require(isinstance(library, AssetLibrary), 'LIBRARY_TYPE', 'an AssetLibrary handle is required')


def _component(name, points, state, reason=None):
    return {'name': name, 'points': points, 'reason': reason or _REASONS[(name, state)]}


def _exclusion(asset_id, kind, status, code, via=None):
    return {'asset_id': asset_id, 'kind': kind, 'status': status, 'code': code, 'detail': _EXCLUSION_DETAILS[code],
            'via': via}


def _license_satisfied(record, status, requirement):
    """Licence fit from what the registry records. Returns None when nothing was requested."""
    if not requirement:
        return None
    if requirement.get('commercial_use') is True:
        # The registry never approves commercial use. Fixture and qualified-recipe statuses are offline
        # scope by definition, and the synthetic test licence is non-commercial, whatever a field says.
        if status in OFFLINE_STATUSES or record.get('license_id') == LICENSE or record.get('commercial_approved') is not True:
            return False
    if 'license_id' in requirement and record.get('license_id') != requirement['license_id']:
        return False
    return True


def _evaluate(library, asset_id, query, published):
    """Return ('candidate', entry) or ('excluded', entry) for one asset of this library's tenant."""
    try:
        record = library.get(asset_id)
        status = library.status(asset_id)
    except ValueError:
        return 'excluded', _exclusion(asset_id, None, None, 'INTEGRITY_FAILURE')
    kind = record['kind']
    if kind != query['kind']:
        return 'excluded', _exclusion(asset_id, kind, status, 'KIND_MISMATCH')
    if status == 'REVOKED':
        return 'excluded', _exclusion(asset_id, kind, status, 'REVOKED')
    if status not in OFFLINE_STATUSES:
        return 'excluded', _exclusion(asset_id, kind, status, 'QUARANTINED')
    closure = resolve_dependencies(library, asset_id)
    if not closure['ok']:
        first = closure['errors'][0]
        code = _DEPENDENCY_CODES.get(first['code'], 'DEPENDENCY_INVALID')
        if first['code'] in ('ASSET_REVOKED', 'ASSET_QUARANTINED'):  # root changed under us; keep the plain code
            code = first['code'][len('ASSET_'):]
        return 'excluded', _exclusion(asset_id, kind, status, code, first.get('asset_id') if code.startswith('DEPENDENCY_') else None)
    try:
        recipe = library.resolve_recipe(asset_id)
    except ValueError:
        return 'excluded', _exclusion(asset_id, kind, status, 'UNRESOLVABLE')
    requirement = query.get('license')
    fit = _license_satisfied(record, status, requirement)
    if fit is False:
        return 'excluded', _exclusion(asset_id, kind, status, 'LICENSE_MISMATCH')
    wanted = set(query['tags'])
    overlap = len(wanted & set(record['tags']))
    if wanted and not overlap:
        return 'excluded', _exclusion(asset_id, kind, status, 'NO_TAG_MATCH')
    op = recipe.get('op') if kind == 'generator' else None
    capability_points = 0
    capability_requested = False
    generator_points = 0
    resource = _component('RESOURCE_HEADROOM', 0, 'not_applicable')
    measured = None
    if kind == 'generator':
        if 'generator' in query and op != query['generator']:
            return 'excluded', _exclusion(asset_id, kind, status, 'GENERATOR_MISMATCH')
        if 'generator' in query:
            generator_points = 200
        entry = published['generators'].get(op)
        capabilities = query.get('capabilities')
        if capabilities:
            capability_requested = True
            met = 0
            if entry is None:
                return 'excluded', _exclusion(asset_id, kind, status, 'MISSING_CAPABILITY')
            if 'lod' in capabilities:
                met += 1 if capabilities['lod'] in entry['lods'] else 0
            if 'layer' in capabilities:
                met += 1 if capabilities['layer'] == entry['layer'] else 0
            roles = capabilities.get('material_roles', [])
            met += sum(1 for role in roles if role in entry['material_roles'])
            required = ('lod' in capabilities) + ('layer' in capabilities) + len(roles)
            if met != required:
                return 'excluded', _exclusion(asset_id, kind, status, 'MISSING_CAPABILITY')
            capability_points = 50 * met
        budget = query.get('budget')
        measured = measure(op, budget['lod'] if budget else 'detail')
        if budget:
            if measured is None:
                return 'excluded', _exclusion(asset_id, kind, status, 'BUDGET_UNVERIFIABLE')
            headrooms = []
            for key, field in BUDGET_KEYS.items():
                if key in budget:
                    if measured[field] > budget[key]:
                        return 'excluded', _exclusion(asset_id, kind, status, 'OVER_BUDGET')
                    headrooms.append((budget[key] - measured[field]) * 1000 // budget[key])
            resource = _component('RESOURCE_HEADROOM', sum(headrooms) // len(headrooms) // 10, 'scored')
        elif measured is None:
            resource = _component('RESOURCE_HEADROOM', 0, None, _NO_DEFAULT_REASON)
        else:
            resource = _component('RESOURCE_HEADROOM', 0, 'no_budget')
    components = [
        _component('TAG_OVERLAP', 100 * overlap, 'matched' if wanted else 'none_wanted'),
        _component('GENERATOR_MATCH', generator_points, 'matched' if generator_points else 'not_requested'),
        _component('CAPABILITY_MATCH', capability_points, 'matched' if capability_requested else 'not_requested'),
        _component('QUALIFICATION_STATUS', 30 if status == 'OFFLINE_RECIPE_QUALIFIED' else 20, status),
        resource,
        _component('LICENSE_FIT', 40 if fit else 0, 'satisfied' if fit else 'no_requirement'),
    ]
    return 'candidate', {'asset_id': asset_id, 'kind': kind, 'status': status, 'score': sum(c['points'] for c in components),
                         'components': components, 'generator': op, 'license_id': record['license_id'],
                         'tags': list(record['tags']), 'measured': measured}


def rank(library, query):
    """Rank this library's assets for ``query``. Advisory only; never approves or selects."""
    _check_library(library)
    normalized = validate_query(query)
    published = generators.capabilities()
    candidates, excluded = [], []
    ids = library.asset_ids()      # includes revoked assets, which are reported as excluded
    for asset_id in ids:
        verdict, entry = _evaluate(library, asset_id, normalized, published)
        (candidates if verdict == 'candidate' else excluded).append(entry)
    candidates.sort(key=lambda c: (-c['score'], c['asset_id']))
    counts = {}
    for entry in excluded:
        counts[entry['code']] = counts.get(entry['code'], 0) + 1
    return {'schema': SCHEMA, 'advisory': True, 'execution_authorized': False, 'commercial_approved': False,
            'tenant': library._tenant, 'query': normalized, 'query_digest': digest(normalized),
            'considered': len(ids), 'matched_total': len(candidates),
            'candidates': candidates[:normalized['limit']], 'excluded': excluded,
            'excluded_counts': dict(sorted(counts.items()))}


def explain(result):
    """Short deterministic plain text for logs and reviews: one line per candidate with its components.

    Raises only DiscoveryRejected, whatever ``result`` contains.
    """
    try:
        return _explain(result)
    except DiscoveryRejected:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        _require(False, 'EXPLAIN_RESULT', 'not a discovery result')


def _explain(result):
    _require(type(result) is dict and result.get('schema') == SCHEMA and type(result.get('candidates')) is list
             and type(result.get('excluded_counts')) is dict, 'EXPLAIN_RESULT', 'not a discovery result')
    lines = ['discovery tenant=%s query=%s kind=%s considered=%d matched=%d shown=%d advisory=%s'
             % (result['tenant'], result['query_digest'][:12], result['query']['kind'], result['considered'],
                result['matched_total'], len(result['candidates']), 'yes' if result['advisory'] else 'NO')]
    for index, candidate in enumerate(result['candidates'], 1):
        parts = ' '.join('%s%+d' % (c['name'], c['points']) for c in candidate['components'] if c['points'])
        what = candidate['kind'] + ('(' + candidate['generator'] + ')' if candidate.get('generator') else '')
        lines.append('%d. %s %s %s score=%d: %s' % (index, candidate['asset_id'][:12], what,
                                                    candidate['status'], candidate['score'], parts or 'no points'))
        notes = [c['name'] + ': ' + c['reason'] for c in candidate['components'] if c['reason'] == _NO_DEFAULT_REASON]
        lines.extend('   note ' + note for note in notes)
    if result['excluded_counts']:
        lines.append('excluded: ' + ' '.join('%s=%d' % item for item in sorted(result['excluded_counts'].items())))
    else:
        lines.append('excluded: none')
    return '\n'.join(lines)


# --------------------------------------------------------------------------- dependencies

def resolve_dependencies(library, asset_id, *, max_depth=8, max_assets=64):
    """Dependency closure of ``asset_id`` in a deterministic topological order, dependencies first.

    Data-dependent problems are returned as ``ok: False`` with stable error codes (``order`` is then
    empty, never a partial closure): ASSET_NOT_FOUND, ASSET_REVOKED, ASSET_QUARANTINED,
    DEPENDENCY_MISSING, DEPENDENCY_REVOKED, DEPENDENCY_QUARANTINED, RECORD_INTEGRITY,
    DEPENDENCY_CYCLE, DEPTH_EXCEEDED, SIZE_EXCEEDED. Malformed arguments raise DiscoveryRejected.
    Uses only ``library.get`` and ``library.status``; a foreign tenant's id is simply not found.
    """
    _check_library(library)
    _require(valid_id(asset_id), 'ARGUMENT_ASSET_ID', 'asset id must be 64 lower-case hex digits')
    _require(_is_int(max_depth) and 0 <= max_depth <= 16, 'ARGUMENT_MAX_DEPTH', 'max_depth must be an integer in 0..16')
    _require(_is_int(max_assets) and 1 <= max_assets <= 256, 'ARGUMENT_MAX_ASSETS', 'max_assets must be an integer in 1..256')
    errors, info, edges = [], {}, {}
    state = {}  # 1 = on the current path, 2 = finished
    stop = []

    def error(code, asset, via=None):
        errors.append({'code': code, 'asset_id': asset, 'via': via})

    def visit(key, depth, parent):
        if stop:
            return
        if state.get(key) == 1:
            error('DEPENDENCY_CYCLE', key, parent)
            return
        if state.get(key) == 2:
            return
        if depth > max_depth:
            error('DEPTH_EXCEEDED', key, parent)
            stop.append(True)
            return
        if len(info) >= max_assets:
            error('SIZE_EXCEEDED', key, parent)
            stop.append(True)
            return
        try:
            record = library.get(key)
            status = library.status(key)
        except ValueError as exc:
            missing = str(exc) == 'asset unavailable'
            if parent is None:
                error('ASSET_NOT_FOUND' if missing else 'RECORD_INTEGRITY', key)
            else:
                error('DEPENDENCY_MISSING' if missing else 'RECORD_INTEGRITY', key, parent)
            state[key] = 2
            return
        info[key] = {'asset_id': key, 'kind': record['kind'], 'status': status}
        if status in ('REVOKED', 'QUARANTINED'):
            error(('ASSET_' if parent is None else 'DEPENDENCY_') + status, key, parent)
        state[key] = 1
        deps = sorted(record['dependencies'])
        edges[key] = deps
        for dep in deps:
            visit(dep, depth + 1, key)
        state[key] = 2

    visit(asset_id, 0, None)
    if not errors:
        # The walk above memoises finished nodes, so it sees each node at the depth of its FIRST visit only.
        # The bound is on the longest path, independent of visiting order: recompute it over the whole graph.
        parents = {}
        for key, deps in edges.items():
            for dep in deps:
                parents.setdefault(dep, []).append(key)
        longest = {}

        def distance(key):
            if key not in longest:
                longest[key] = 0 if key == asset_id else 1 + max(distance(parent) for parent in parents[key])
            return longest[key]

        deep = sorted(key for key in info if distance(key) > max_depth)
        if deep:
            via = min(parent for parent in parents[deep[0]] if distance(parent) + 1 == distance(deep[0]))
            error('DEPTH_EXCEEDED', deep[0], via)
    errors.sort(key=lambda e: (e['code'], e['asset_id'], e['via'] or ''))
    order = []
    if not errors:
        # Kahn's algorithm, lowest asset id first among the ready ones: independent of traversal order.
        remaining = {key: len(deps) for key, deps in edges.items()}
        users = {key: [] for key in edges}
        for key, deps in edges.items():
            for dep in deps:
                users[dep].append(key)
        ready = [key for key, count in remaining.items() if count == 0]
        heapq.heapify(ready)
        while ready:
            key = heapq.heappop(ready)
            order.append(key)
            for user in users[key]:
                remaining[user] -= 1
                if remaining[user] == 0:
                    heapq.heappush(ready, user)
        if len(order) != len(edges):  # unreachable after the cycle guard; fail closed regardless
            order = []
            error('DEPENDENCY_CYCLE', asset_id)
    return {'schema': DEPENDENCY_SCHEMA, 'advisory': True, 'execution_authorized': False, 'commercial_approved': False,
            'tenant': library._tenant, 'asset_id': asset_id, 'max_depth': max_depth, 'max_assets': max_assets,
            'ok': not errors, 'order': order, 'assets': [info[key] for key in order], 'errors': errors}


__all__ = ['DiscoveryRejected', 'SCHEMA', 'DEPENDENCY_SCHEMA', 'explain', 'measure', 'rank', 'resolve_dependencies',
           'validate_query']
