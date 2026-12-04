"""character_mannequin.v1: a proportioned humanoid mannequin on a skeleton of MSL group nodes.

The skeleton is a hierarchy of group nodes with stable joint roles::

    hips -> spine -> chest -> neck -> head
    chest -> shoulder_{l,r} -> elbow_{l,r} -> wrist_{l,r}
    hips  -> hip_{l,r} -> knee_{l,r} -> ankle_{l,r}

Every joint group is a node whose id is the hash of the instance id and the
joint name, so a pose, a seed, a placement or a level of detail never renames a
joint. A pose is a closed table of joint rotations (``POSES``); every angle is a
multiple of 5 degrees and is turned into a quaternion by ``core.quaternion``.

Conventions: the figure faces -Y (the Blender front view looks at its face), +Z
is up, the character's left side is +X. Lengths are integer millimetres derived
from ``height_cm`` and ``build`` only (``skeleton`` and ``identity`` use nothing
else). The hips are placed so that the lowest sole of the pose rests on z = 0;
that height comes from an integer forward-kinematics pass over a table of
fixed-point sines (no trigonometry reaches an emitted number).

Collision classes: the pelvis, abdomen, chest, neck and head are ``solid`` and
are stacked vertically so they only ever touch. Limbs, hands, feet and joint
balls are ``detail``: a rotated limb has an axis-aligned box that would falsely
collide with the torso, so limbs must not count as solids.

Foundation API for later rigging work: ``skeleton(params)``, ``identity(params)``
and ``POSES``.
"""
from .core import IDENTITY, closed_params, multiply, quaternion, require
from ...msl_v2.normalize import digest

OP = 'character_mannequin.v1'
ROLES = ('body', 'top', 'bottom', 'accent')
LAYER = 'ground'

POSE_NAMES = ('t_pose', 'a_pose', 'stride', 'reach', 'seated')
BUILDS = ('slim', 'average', 'heavy')
PARAMS = {'height_cm': ('int', 140, 210), 'build': ('enum', BUILDS), 'pose': ('enum', POSE_NAMES), 'mirror': ('bool',)}
IDENTITY_SCHEMA = 'musitu.studio.character-identity.v1'

JOINTS = ('hips', 'spine', 'chest', 'neck', 'head',
          'shoulder_l', 'elbow_l', 'wrist_l', 'shoulder_r', 'elbow_r', 'wrist_r',
          'hip_l', 'knee_l', 'ankle_l', 'hip_r', 'knee_r', 'ankle_r')
PARENT = {'hips': None, 'spine': 'hips', 'chest': 'spine', 'neck': 'chest', 'head': 'neck',
          'shoulder_l': 'chest', 'elbow_l': 'shoulder_l', 'wrist_l': 'elbow_l',
          'shoulder_r': 'chest', 'elbow_r': 'shoulder_r', 'wrist_r': 'elbow_r',
          'hip_l': 'hips', 'knee_l': 'hip_l', 'ankle_l': 'knee_l',
          'hip_r': 'hips', 'knee_r': 'hip_r', 'ankle_r': 'knee_r'}
BUILD_PERCENT = {'slim': 88, 'average': 100, 'heavy': 128}

# Pose table: joint -> [(axis, degrees)]. Rotations are composed in the listed order (the first entry
# is the outermost), each angle is a multiple of 5. Axis x flexes forward/back, y spreads sideways,
# z twists. At rest every limb hangs down (-Z). A positive x turn of a hanging limb swings it toward
# +Y (backwards); a negative y turn of the left arm lifts it to +X.
POSES = {
    't_pose': {'shoulder_l': [('y', -90)], 'shoulder_r': [('y', 90)]},
    'a_pose': {'shoulder_l': [('y', -35)], 'shoulder_r': [('y', 35)],
               'elbow_l': [('x', -10)], 'elbow_r': [('x', -10)]},
    # left leg forward, right arm forward, torso twisted against the hips
    'stride': {'chest': [('z', 10)],
               'hip_l': [('x', -30)], 'knee_l': [('x', 15)], 'ankle_l': [('x', 15)],
               'hip_r': [('x', 20)], 'knee_r': [('x', 5)], 'ankle_r': [('x', -25)],
               'shoulder_r': [('x', -35)], 'elbow_r': [('x', -30)],
               'shoulder_l': [('x', 30)], 'elbow_l': [('x', -15)]},
    # a lunge: left arm high forward, right arm level, front knee bent
    'reach': {'hip_l': [('x', -40)], 'knee_l': [('x', 50)], 'ankle_l': [('x', -10)],
              'hip_r': [('x', 30)], 'ankle_r': [('x', -30)],
              'shoulder_l': [('x', -150)],
              'shoulder_r': [('x', -90)], 'elbow_r': [('x', -20)]},
    # thighs level, shins vertical, forearms resting forward
    'seated': {'hip_l': [('x', -90)], 'knee_l': [('x', 90)], 'hip_r': [('x', -90)], 'knee_r': [('x', 90)],
               'shoulder_l': [('x', -20)], 'elbow_l': [('x', -70)],
               'shoulder_r': [('x', -20)], 'elbow_r': [('x', -70)]},
}

# Fixed-point sines (x100000) of 0..90 degrees in steps of 5: constants, so no math library is involved.
_SIN = (0, 8716, 17365, 25882, 34202, 42262, 50000, 57358, 64279, 70711,
        76604, 81915, 86603, 90631, 93969, 96593, 98481, 99619, 100000)
_ONE = 100000

PREVIEW_PALETTE = {
    'body': {'base_color': [0.80, 0.66, 0.55], 'metallic': 0.0, 'roughness': 0.6, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'top': {'base_color': [0.12, 0.38, 0.75], 'metallic': 0.0, 'roughness': 0.7, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'bottom': {'base_color': [0.16, 0.17, 0.22], 'metallic': 0.0, 'roughness': 0.75, 'emission_color': [0, 0, 0], 'emission_strength': 0},
    'accent': {'base_color': [0.95, 0.62, 0.08], 'metallic': 0.3, 'roughness': 0.4, 'emission_color': [0, 0, 0], 'emission_strength': 0},
}


def check(params):
    return closed_params(params, PARAMS)


def _ev(value):
    """Even millimetres, so stacked boxes touch exactly."""
    return value // 2 * 2


def _layout(height_cm, build):
    """Every proportion of the character in integer millimetres: a function of height and build only."""
    require(type(height_cm) is int and 140 <= height_cm <= 210, 'GENERATOR_PARAM_RANGE', 'height_cm')
    require(type(build) is str and build in BUILD_PERCENT, 'GENERATOR_PARAM_ENUM', 'build')
    h = height_cm * 10
    b = BUILD_PERCENT[build]

    def length(permille):
        return _ev(h * permille // 1000)

    def width(permille):
        return _ev(h * permille * b // 100000)

    lay = {'height_mm': h, 'build_percent': b,
           'foot_h': length(40), 'shin': length(245), 'thigh': length(235),
           'pelvis_up': length(60), 'pelvis_below': length(50), 'abdomen': length(120), 'chest': length(130),
           'neck': length(50), 'head_h': length(120), 'upper_arm': length(175), 'forearm': length(150),
           'hand': length(95), 'shoulder_drop': length(25),
           'pelvis_w': width(185), 'pelvis_d': width(120), 'abdomen_w': width(180), 'abdomen_d': width(115),
           'chest_w': width(215), 'chest_d': width(125), 'neck_t': _ev(length(55) * (100 + b) // 200),
           'head_w': length(95), 'head_d': length(115),
           'upper_t': width(60), 'fore_t': width(50), 'hand_w': width(45), 'hand_t': length(25),
           'thigh_t': width(85), 'shin_t': width(62), 'foot_w': width(50), 'foot_len': length(150)}
    lay['thigh_d'] = lay['thigh_t']
    lay['shin_d'] = lay['shin_t']
    lay['shoulder_x'] = lay['chest_w'] // 2 + lay['upper_t'] // 2
    lay['hip_x'] = lay['pelvis_w'] // 2 - lay['thigh_t'] // 2
    lay['leg'] = lay['thigh'] + lay['shin'] + lay['foot_h']
    return lay


def skeleton(params):
    """Joints in stable order: ``{'joint', 'parent', 'rest_offset_mm', 'length_mm'}``.

    Derived from ``height_cm`` and ``build`` only. ``rest_offset_mm`` is relative to the parent joint in the
    standing rest pose (the hips offset is the hip height above the ground); ``length_mm`` is the bone from the
    joint to its child (head: to the crown, wrist: hand length, ankle: to the sole).
    """
    require(type(params) is dict, 'GENERATOR_PARAMS')
    lay = _layout(params.get('height_cm'), params.get('build'))
    offsets = {'hips': (0, 0, lay['leg']), 'spine': (0, 0, lay['pelvis_up']), 'chest': (0, 0, lay['abdomen']),
               'neck': (0, 0, lay['chest']), 'head': (0, 0, lay['neck'])}
    lengths = {'hips': lay['pelvis_up'], 'spine': lay['abdomen'], 'chest': lay['chest'], 'neck': lay['neck'],
               'head': lay['head_h']}
    for side, sign in (('l', 1), ('r', -1)):
        offsets['shoulder_' + side] = (sign * lay['shoulder_x'], 0, lay['chest'] - lay['shoulder_drop'])
        offsets['elbow_' + side] = (0, 0, -lay['upper_arm'])
        offsets['wrist_' + side] = (0, 0, -lay['forearm'])
        offsets['hip_' + side] = (sign * lay['hip_x'], 0, 0)
        offsets['knee_' + side] = (0, 0, -lay['thigh'])
        offsets['ankle_' + side] = (0, 0, -lay['shin'])
        lengths.update({'shoulder_' + side: lay['upper_arm'], 'elbow_' + side: lay['forearm'],
                        'wrist_' + side: lay['hand'], 'hip_' + side: lay['thigh'], 'knee_' + side: lay['shin'],
                        'ankle_' + side: lay['foot_h']})
    return [{'joint': joint, 'parent': PARENT[joint], 'rest_offset_mm': list(offsets[joint]),
             'length_mm': lengths[joint]} for joint in JOINTS]


def identity(params):
    """The record that defines one character: its proportions and skeleton, never its pose or placement."""
    require(type(params) is dict and {'height_cm', 'build'} <= set(params) <= set(PARAMS), 'GENERATOR_PARAMS')
    lay = _layout(params['height_cm'], params['build'])
    proportions = dict(lay)
    proportions['build'] = params['build']
    proportions['height_cm'] = params['height_cm']
    bones = skeleton(params)
    return {'schema': IDENTITY_SCHEMA, 'height_cm': params['height_cm'], 'build': params['build'],
            'proportions': proportions, 'skeleton': bones,
            'character_sha256': digest({'proportions': proportions, 'skeleton': bones}),
            'execution_authorized': False, 'commercial_approved': False}


def footprint_mm(params):
    """The arm span of a T pose, as a square: every pose, solid or not, fits inside it."""
    check(params)
    lay = _layout(params['height_cm'], params['build'])
    half = lay['shoulder_x'] + lay['upper_arm'] + lay['forearm'] + lay['hand'] + _ev(lay['height_mm'] * 15 // 1000)
    return 2 * half, 2 * half


# ---- integer forward kinematics (ground contact only) ----------------------------------------------------------
def _sin(degrees):
    degrees %= 360
    if degrees > 180:
        return -_sin(degrees - 180)
    if degrees > 90:
        degrees = 180 - degrees
    return _SIN[degrees // 5]


def _rotation(sequence):
    """Fixed-point matrix of a rotation list, composed in listed order (the same order as ``_quat``)."""
    matrix = ((_ONE, 0, 0), (0, _ONE, 0), (0, 0, _ONE))
    for axis, degrees in sequence:
        s, c = _sin(degrees), _sin(degrees + 90)
        step = {'x': ((_ONE, 0, 0), (0, c, -s), (0, s, c)),
                'y': ((c, 0, s), (0, _ONE, 0), (-s, 0, c)),
                'z': ((c, -s, 0), (s, c, 0), (0, 0, _ONE))}[axis]
        matrix = tuple(tuple(sum(matrix[r][k] * step[k][col] for k in range(3)) // _ONE for col in range(3))
                       for r in range(3))
    return matrix


def _apply(matrix, vector):
    return tuple(sum(matrix[r][c] * vector[c] for c in range(3)) // _ONE for r in range(3))


def _quat(sequence):
    q = IDENTITY
    for axis, degrees in sequence:
        q = multiply(q, quaternion(axis, degrees))
    return q


def pose_rotations(pose, mirror=False):
    """Joint -> rotation list for one pose, optionally mirrored left/right (a reflection across x = 0)."""
    require(pose in POSES, 'GENERATOR_PARAM_ENUM', 'pose')
    table = POSES[pose]
    if not mirror:
        return {joint: list(table.get(joint, ())) for joint in JOINTS}
    out = {}
    for joint in JOINTS:
        source = joint[:-1] + {'l': 'r', 'r': 'l'}[joint[-1]] if joint[-2:] in ('_l', '_r') else joint
        out[joint] = [(axis, degrees if axis == 'x' else -degrees) for axis, degrees in table.get(source, ())]
    return out


def _foot_corners(lay):
    yc = -_ev(lay['foot_len'] * 20 // 100)
    return [(sx * lay['foot_w'] // 2, yc + sy * lay['foot_len'] // 2, -lay['foot_h'] * dz)
            for sx in (-1, 1) for sy in (-1, 1) for dz in (0, 1)]


def hips_height(lay, rotations):
    """Hip height above the ground (mm) at which the lowest foot corner of this pose touches z = 0."""
    base = _rotation(rotations['hips'])
    lowest = None
    for side, sign in (('l', 1), ('r', -1)):
        r_hip = _rotation(rotations['hip_' + side])
        r_knee = _rotation(rotations['knee_' + side])
        r_ankle = _rotation(rotations['ankle_' + side])
        frame_hip = tuple(tuple(sum(base[r][k] * r_hip[k][c] for k in range(3)) // _ONE for c in range(3)) for r in range(3))
        frame_knee = tuple(tuple(sum(frame_hip[r][k] * r_knee[k][c] for k in range(3)) // _ONE for c in range(3)) for r in range(3))
        frame_foot = tuple(tuple(sum(frame_knee[r][k] * r_ankle[k][c] for k in range(3)) // _ONE for c in range(3)) for r in range(3))
        hip = _apply(base, (sign * lay['hip_x'], 0, 0))
        knee = tuple(a + b for a, b in zip(hip, _apply(frame_hip, (0, 0, -lay['thigh']))))
        ankle = tuple(a + b for a, b in zip(knee, _apply(frame_knee, (0, 0, -lay['shin']))))
        for corner in _foot_corners(lay):
            z = ankle[2] + _apply(frame_foot, corner)[2]
            lowest = z if lowest is None else min(lowest, z)
    return -lowest


# ---- emission --------------------------------------------------------------------------------------------------
def _side(joint):
    return 'l' if joint.endswith('_l') else 'r'


def generate(build, params):
    params = check(params)
    lay = _layout(params['height_cm'], params['build'])
    rotations = pose_rotations(params['pose'], params['mirror'])
    hips_z = hips_height(lay, rotations)
    if build.lod == 'impostor':
        return _impostor(build, lay, hips_z)
    offsets = {s['joint']: tuple(s['rest_offset_mm']) for s in skeleton(params)}
    offsets['hips'] = (0, 0, hips_z)
    for joint in JOINTS:
        build.group(joint, offsets[joint], parent=PARENT[joint] or 'root', rotation=_quat(rotations[joint]))
    detail = build.detail()
    _torso(build, lay)
    for side, sign in (('l', 1), ('r', -1)):
        _arm(build, lay, side, detail)
        _leg(build, lay, side, detail)
    if params['pose'] == 'seated':
        _seat(build, lay, hips_z)
    return {'joints': len(JOINTS), 'hips_mm': hips_z, 'pose': params['pose']}


def _torso(build, lay):
    below, up = lay['pelvis_below'], lay['pelvis_up']
    pelvis_h = below + up
    build.box('bone:hips', (lay['pelvis_w'], lay['pelvis_d'], pelvis_h), (0, 0, -below + pelvis_h // 2), 'bottom',
              parent='hips')
    build.box('bone:spine', (lay['abdomen_w'], lay['abdomen_d'], lay['abdomen']), (0, 0, lay['abdomen'] // 2), 'top',
              parent='spine')
    build.box('bone:chest', (lay['chest_w'], lay['chest_d'], lay['chest']), (0, 0, lay['chest'] // 2), 'top',
              parent='chest')
    build.cylinder('bone:neck', (lay['neck_t'], lay['neck_t'], lay['neck']), (0, 0, lay['neck'] // 2), 'body',
                   parent='neck')
    build.sphere('bone:head', (lay['head_w'], lay['head_d'], lay['head_h']), (0, 0, lay['head_h'] // 2), 'body',
                 parent='head')


def _ball(build, joint, size, parent=None):
    build.sphere('ball:' + joint, (size, size, size), (0, 0, 0), 'accent', parent=parent or joint, cls='detail')


def _arm(build, lay, side, detail):
    shoulder, elbow, wrist = 'shoulder_' + side, 'elbow_' + side, 'wrist_' + side
    upper, fore = lay['upper_arm'], lay['forearm']
    reach = fore if detail else fore + lay['hand']   # proxy: one segment from the elbow to the fingertips
    build.box('bone:' + shoulder, (lay['upper_t'], lay['upper_t'], upper), (0, 0, -(upper // 2)), 'top',
              parent=shoulder, cls='detail')
    build.box('bone:' + elbow, (lay['fore_t'], lay['fore_t'], reach), (0, 0, -(reach // 2)), 'body',
              parent=elbow, cls='detail')
    if detail:
        build.box('bone:' + wrist, (lay['hand_w'], lay['hand_t'], lay['hand']), (0, 0, -(lay['hand'] // 2)), 'body',
                  parent=wrist, cls='detail')
        _ball(build, shoulder, _ev(lay['upper_t'] * 120 // 100))
        _ball(build, elbow, _ev(lay['fore_t'] * 115 // 100))
        _ball(build, wrist, _ev(lay['fore_t'] * 100 // 100))


def _leg(build, lay, side, detail):
    hip, knee, ankle = 'hip_' + side, 'knee_' + side, 'ankle_' + side
    thigh, shin = lay['thigh'], lay['shin']
    reach = shin if detail else shin + lay['foot_h']   # proxy: one shin segment down to the sole
    build.box('bone:' + hip, (lay['thigh_t'], lay['thigh_d'], thigh), (0, 0, -(thigh // 2)), 'bottom', parent=hip,
              cls='detail')
    build.box('bone:' + knee, (lay['shin_t'], lay['shin_d'], reach), (0, 0, -(reach // 2)), 'bottom', parent=knee,
              cls='detail')
    if detail:
        build.box('bone:' + ankle, (lay['foot_w'], lay['foot_len'], lay['foot_h']),
                  (0, -_ev(lay['foot_len'] * 20 // 100), -(lay['foot_h'] // 2)), 'accent', parent=ankle, cls='detail')
        _ball(build, hip, _ev(lay['thigh_t'] * 115 // 100))
        _ball(build, knee, _ev(lay['shin_t'] * 120 // 100))
        _ball(build, ankle, _ev(lay['shin_t'] * 90 // 100))


def _seat(build, lay, hips_z):
    top = hips_z - lay['pelvis_below']
    slab = _ev(lay['height_mm'] * 25 // 1000)
    build.box('prop:seat', (lay['pelvis_w'] + _ev(lay['height_mm'] * 80 // 1000), lay['pelvis_d'] + _ev(lay['height_mm'] * 90 // 1000), slab),
              (0, 0, top - slab // 2), 'accent', cls='surface')
    post = top - slab
    build.cylinder('prop:post', (_ev(lay['height_mm'] * 60 // 1000),) * 2 + (post,), (0, 0, post // 2), 'accent',
                   cls='surface')


def _impostor(build, lay, hips_z):
    low = hips_z - lay['pelvis_below']
    torso_h = lay['pelvis_below'] + lay['pelvis_up'] + lay['abdomen'] + lay['chest']
    build.box('impostor/legs', (2 * lay['hip_x'] + lay['thigh_t'], lay['thigh_d'], low), (0, 0, low // 2), 'bottom')
    build.box('impostor/torso', (lay['chest_w'], lay['chest_d'], torso_h), (0, 0, low + torso_h // 2), 'top')
    head_h = lay['neck'] + lay['head_h']
    build.box('impostor/head', (lay['head_w'], lay['head_d'], head_h), (0, 0, low + torso_h + head_h // 2), 'body')
    return {'joints': 0, 'hips_mm': hips_z}
