"""Experimental skeleton-proportion prealignment for geometry-cage ablations.

This is a common spatial skinning field, not a transfer of garment weights. Bone
segments come from reviewed world-space anatomical landmarks; transverse scales
come from body cross sections. Body, cage and every garment use the same field.
The caller must rebind the residual cage in the prealigned coordinate space.
Original armatures, skinning weights and body-rule tables are never modified.
"""
import numpy as np


def _frame(a, b, forward):
    axis = b - a
    length = np.linalg.norm(axis)
    if length < 1e-12:
        raise ValueError('Coincident prealignment landmarks')
    axis /= length
    normal = forward - axis * np.dot(forward, axis)
    if np.linalg.norm(normal) < 1e-10:
        auxiliary = np.eye(3)[np.argmin(abs(axis))]
        normal = auxiliary - axis * np.dot(auxiliary, axis)
    normal /= np.linalg.norm(normal)
    return np.stack((axis, normal, np.cross(axis, normal))), length


def _forward(lm):
    value = np.cross(lm['SHOULDER_L'] - lm['SHOULDER_R'], lm['NECK'] - lm['PELVIS'])
    norm = np.linalg.norm(value)
    if norm < 1e-12:
        raise ValueError('Degenerate anatomical frame')
    return value / norm


def _segments(lm):
    # One torso segment avoids treating different spine subdivisions as exact
    # homologues. Clavicles bridge the torso and upper arms continuously.
    result = [('TORSO', 'PELVIS', 'NECK', ['TORSO', 'CHEST_L', 'CHEST_R'])]
    for side in ('L', 'R'):
        result += [(f'CLAVICLE_{side}', 'NECK', f'SHOULDER_{side}', []),
                   (f'UPPER_ARM_{side}', f'SHOULDER_{side}', f'ELBOW_{side}', [f'ARM_{side}']),
                   (f'LOWER_ARM_{side}', f'ELBOW_{side}', f'WRIST_{side}', [f'ARM_{side}']),
                   (f'UPPER_LEG_{side}', f'HIP_{side}', f'KNEE_{side}', [f'LEG_{side}']),
                   (f'LOWER_LEG_{side}', f'KNEE_{side}', f'ANKLE_{side}', [f'LEG_{side}']),
                   (f'FOOT_{side}', f'ANKLE_{side}', f'TOE_{side}', [f'LEG_{side}'])]
        if f'MIDDLE_PROXIMAL_{side}' in lm:
            result.append((f'HAND_{side}', f'WRIST_{side}', f'MIDDLE_PROXIMAL_{side}', [f'HAND_{side}']))
        for digit in ('THUMB', 'INDEX', 'MIDDLE', 'RING', 'LITTLE'):
            joints = [f'{digit}_{joint}_{side}' for joint in ('PROXIMAL', 'INTERMEDIATE', 'DISTAL', 'TIP')]
            for i, (a, b) in enumerate(zip(joints, joints[1:])):
                if a in lm and b in lm:
                    result.append((f'{digit}_{i}_{side}', a, b, [f'DIGIT_{digit}_{side}']))
    return result


def _section(body, labels, a, frame, length):
    points = np.asarray(body['points'], float)
    local = (points - a) @ frame.T
    mask = np.isin(body['regions'], labels) & (local[:, 0] > .2 * length) & (local[:, 0] < .8 * length)
    if mask.sum() < 8:
        return None
    # Robust cross-sectional width, not a breast/nipple bone pivot or a single
    # maximum that could be dominated by one unusual surface feature.
    lower, upper = np.quantile(local[mask, 1:], [.1, .9], axis=0)
    widths = (upper - lower) * .5
    if np.any(widths < length * 1e-4):
        return None
    radial = float(np.quantile(np.linalg.norm(local[mask, 1:], axis=1), .65))
    return widths, radial, int(mask.sum())


def build(source_landmarks, target_landmarks, source_body, target_body):
    source = {k: np.asarray(v, float) for k, v in source_landmarks.items()}
    target = {k: np.asarray(v, float) for k, v in target_landmarks.items()}
    sfwd, tfwd = _forward(source), _forward(target)
    default_scale = np.linalg.norm(target['NECK'] - target['PELVIS']) / np.linalg.norm(source['NECK'] - source['PELVIS'])
    bones = []
    for name, a, b, labels in _segments(source):
        if a not in target or b not in target:
            raise ValueError('Missing target anatomical landmark for ' + name)
        sf, sl = _frame(source[a], source[b], sfwd)
        tf, tl = _frame(target[a], target[b], tfwd)
        ss = _section(source_body, labels, source[a], sf, sl)
        ts = _section(target_body, labels, target[a], tf, tl)
        radial = ts[0] / ss[0] if ss is not None and ts is not None else np.repeat(default_scale, 2)
        # Conservative, explicit bounds on measured anisotropic scale. A large
        # mismatch remains for the residual cage rather than silently exploding.
        radial = np.clip(radial, default_scale * .5, default_scale * 2.)
        linear = sf.T @ np.diag([tl / sl, *radial]) @ tf
        radius = max(ss[1] if ss is not None else .18 * sl, .10 * sl)
        bones.append({'name': name, 'a': a, 'b': b,
                      'source_head': source[a].tolist(), 'source_tail': source[b].tolist(),
                      'target_head': target[a].tolist(), 'target_tail': target[b].tolist(),
                      'linear': linear.tolist(), 'translation': (target[a] - source[a] @ linear).tolist(),
                      'radius': radius, 'axial_scale': tl / sl, 'transverse_scales': radial.tolist(),
                      'section_samples': [ss[2] if ss else 0, ts[2] if ts else 0]})
    return {'version': 1, 'kind': 'anatomical segment affine skinning with continuous capsule weights',
            'bones': bones, 'changes_original_rigs_or_weights': False,
            'torso_policy': 'single pelvis-neck segment, independent of spine subdivision',
            'body_reference': 'reviewed flat-foot baseline'}


def deform(points, model, *, chunk_size=2048):
    points = np.asarray(points, float)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all():
        raise ValueError('Prealignment requires finite world-space N x 3 points')
    if model.get('version') != 1 or not model.get('bones'):
        raise ValueError('Unsupported or empty prealignment model')
    bones = model['bones']
    heads = np.array([b['source_head'] for b in bones]); tails = np.array([b['source_tail'] for b in bones])
    axis = tails - heads; length2 = np.sum(axis * axis, axis=1)
    radii2 = np.array([b['radius'] ** 2 for b in bones])
    linear = np.array([b['linear'] for b in bones]); shifts = np.array([b['translation'] for b in bones])
    if np.any(length2 <= 0) or np.any(radii2 <= 0):
        raise ValueError('Invalid skeletal segment or influence radius')
    output = np.empty_like(points)
    for start in range(0, len(points), chunk_size):
        p = points[start:start + chunk_size]
        delta = p[:, None, :] - heads
        t = np.clip(np.einsum('vsi,si->vs', delta, axis) / length2, 0., 1.)
        distance2 = np.sum((delta - t[:, :, None] * axis) ** 2, axis=2)
        weights = radii2 / (distance2 + radii2) ** 2
        weights /= weights.sum(axis=1, keepdims=True)
        transformed = np.einsum('vi,sij->vsj', p, linear) + shifts
        output[start:start + len(p)] = np.einsum('vs,vsj->vj', weights, transformed)
    if not np.isfinite(output).all():
        raise ValueError('Non-finite skeleton prealignment output')
    return output


def jacobians(points, model, *, step):
    """Numerical derivative of the COMPLETE blend, including weight derivatives."""
    if step <= 0:
        raise ValueError('Positive finite-difference step required')
    result = np.empty((len(points), 3, 3))
    for axis in range(3):
        shift = np.eye(3)[axis] * step
        result[:, axis, :] = (deform(points + shift, model) - deform(points - shift, model)) / (2 * step)
    return result
