"""同边对称，对位反对称。低秩基底只从参考局的共现结构学习，不读胜负。"""

from dataclasses import dataclass

import numpy as np
from scipy.sparse import csr_matrix


def incidence(cards, width):
    """每个普通局各有两行 0/1 向量，列 0 留给样本外的英雄。"""
    out = np.zeros((*cards.shape[:2], width))
    np.put_along_axis(out, cards, 1., axis=2)
    out[:, :, 0] = 0.
    return out


def embedding(teams, weights, rank=6):
    """同边、对边共现扣除边际热度。低频英雄向零收缩。"""
    a, b = teams.transpose(1, 0, 2)
    counts = weights @ (a+b)
    base = counts / (2*weights.sum())
    ally = a.T @ (weights[:, None]*a) + b.T @ (weights[:, None]*b)
    enemy = a.T @ (weights[:, None]*b) + b.T @ (weights[:, None]*a)
    np.fill_diagonal(ally, 0)
    centered = np.hstack([ally - .8*np.outer(counts, base), enemy - np.outer(counts, base)])
    features = centered / (counts[:, None] + 12)
    # 投影只需要左奇异空间，用等价的小阶 Gram 矩阵。
    _, vectors = np.linalg.eigh(features @ features.T)
    u = vectors[:, -rank:] * np.sqrt(np.count_nonzero(counts) / rank)
    u = u * (counts / (12 + counts))[:, None]
    return u / np.maximum(1, np.linalg.norm(u, axis=1, keepdims=True))


@dataclass
class Basis:
    vectors: np.ndarray
    scale: float = .10

    def design(self, teams):
        a, b = teams.transpose(1, 0, 2)
        x, y = a @ self.vectors, b @ self.vectors
        outer = lambda p, q: np.einsum("bi,bj->bij", p, q)
        self_terms = (a-b) @ outer(self.vectors, self.vectors).reshape(len(self.vectors), -1)
        ally = .5 * ((outer(x, x) - outer(y, y)).reshape(len(x), -1) - self_terms)
        enemy = .5 * (outer(x, y) - outer(y, x)).reshape(len(x), -1)
        return csr_matrix(self.scale * np.hstack([ally, enemy]))

    def decode(self, coef):
        u = self.vectors
        a, b = self.scale * coef.reshape(2, u.shape[1], u.shape[1])
        return u @ ((a+a.T)/2) @ u.T, u @ ((b-b.T)/2) @ u.T


class Pairs:
    """稀疏独立交互的对照。无需为从未观察的配对分配参数。"""

    def __init__(self, width, scale=.04):
        self.width, self.scale = width, scale
        self.keys = {}

    def design(self, cards):
        ptr, cols, values = [0], [], []
        for blue, red in cards.tolist():
            for side, sign in ((blue, 1), (red, -1)):
                for i, h in enumerate(side):
                    for k in side[i+1:]:
                        key = (0, min(h, k), max(h, k))
                        cols.append(self.keys.setdefault(key, len(self.keys)))
                        values.append(sign*self.scale)
            for h in blue:
                for k in red:
                    key = (1, min(h, k), max(h, k))
                    cols.append(self.keys.setdefault(key, len(self.keys)))
                    values.append(self.scale if h < k else -self.scale)
            ptr.append(len(values))
        return csr_matrix((values, cols, ptr), shape=(len(cards), len(self.keys)))

    def decode(self, coef):
        result = np.zeros((2, self.width, self.width))
        for (kind, h, k), index in self.keys.items():
            value = coef[index] * self.scale
            result[kind, h, k] = value
            result[kind, k, h] = -value if kind else value
        return tuple(result)
