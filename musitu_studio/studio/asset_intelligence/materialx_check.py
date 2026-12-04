"""Replayable check of what a real MaterialX library said about Studio's exported documents.

``materials.materialx_document`` writes MaterialX text offline. Whether that text is valid
MaterialX can only be decided by a MaterialX implementation, so the fixed script
``msl_native/materialx_oracle.py`` asks the library bundled with the pinned Blender and this
module checks its answer against the documents regenerated from source. Structural validity
only: no renderer equivalence is claimed.
"""
from . import materials
from .registry import sha

ORACLE = 'musitu.studio.materialx-oracle.v1'
NODEDEF = 'ND_open_pbr_surface_surfaceshader'
INPUTS = {'base_color': 'color3', 'base_metalness': 'float', 'specular_roughness': 'float', 'emission_color': 'color3',
          'emission_luminance': 'float'}


class MaterialXMismatch(ValueError):
    def __init__(self, code, detail=''):
        self.code = code
        super().__init__(code + (': ' + detail if detail else ''))


def require(ok, code, detail=''):
    if not ok:
        raise MaterialXMismatch(code, detail)


def starter_pack_documents():
    """Deterministic name -> MaterialX text for every recipe of the starter pack."""
    documents = {}
    for tags, recipe in materials.standard_library():
        base = '_'.join(tags)[:40].replace('-', '_')
        name, serial = base, 1
        while name in documents:
            serial += 1
            name = '%s_%d' % (base, serial)
        documents[name] = materials.materialx_document(name, materials.compile_recipe(recipe))
    return documents


def check_oracle(documents, oracle):
    """Check a MaterialX oracle report against the regenerated documents. Raises only MaterialXMismatch."""
    try:
        return _check_oracle(documents, oracle)
    except MaterialXMismatch:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        raise MaterialXMismatch('MATERIALX_ORACLE_SHAPE') from None


def _check_oracle(documents, oracle):
    require(oracle.get('schema') == ORACLE and oracle.get('open_pbr_nodedef') is True, 'MATERIALX_ORACLE_LIBRARY')
    require(str(oracle.get('materialx_version', '')).startswith('1.39.'), 'MATERIALX_ORACLE_VERSION')
    require(set(oracle['documents']) == set(documents), 'MATERIALX_ORACLE_DOCUMENT_SET')
    for name, text in documents.items():
        item = oracle['documents'][name]
        require(item['sha256'] == sha(text.encode()), 'MATERIALX_ORACLE_INPUT', name)
        require(item['valid'] is True and item['message'] == '', 'MATERIALX_ORACLE_INVALID', name)
        require(item['shader_nodes'] == 1 and item['material_nodes'] == 1 and item['material_binds_shader'] is True
                and item['nodedef'] == NODEDEF, 'MATERIALX_ORACLE_STRUCTURE', name)
        require({k: v['type'] for k, v in item['inputs'].items()} == INPUTS
                and all(v['declared_type'] == v['type'] for v in item['inputs'].values()), 'MATERIALX_ORACLE_INPUT_TYPES', name)
    return {'oracle': ORACLE, 'materialx_version': oracle['materialx_version'], 'documents': len(documents),
            'status': 'MATERIALX_STRUCTURALLY_VALID', 'equivalence': 'NOT_CLAIMED'}
