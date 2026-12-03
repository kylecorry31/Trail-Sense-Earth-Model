"""
Trains the fold networks of scripts/weather/network.py together on the GPU (or CPU without one), with the same loss,
L2 penalty, initialization, batch size and Adam settings as network.train, and returns Networks that
network.Network can predict with.
"""
import math

import numpy as np
import torch

from scripts.weather import network as wn


def group_tensors(device):
    """The softmax groups as a padded index matrix, a mask of its real entries, and the sigmoid outputs"""
    size = max(len(g) for g in wn.GROUP_COLUMNS) if wn.GROUP_COLUMNS else 1
    index = torch.zeros(len(wn.GROUP_COLUMNS), size, dtype=torch.long)
    real = torch.zeros(len(wn.GROUP_COLUMNS), size, dtype=torch.bool)
    for i, group in enumerate(wn.GROUP_COLUMNS):
        index[i, :len(group)] = torch.tensor(group)
        real[i, :len(group)] = True
    return index.to(device), real.to(device), torch.tensor(wn.SIGMOID_COLUMNS, dtype=torch.long, device=device)


def train_folds(X, Y, known, masks, options, seed=None):
    """
    One Network for each boolean mask in masks, trained on the rows it selects. Y is the label of each row, or has a
    first axis of one set of soft labels for each mask (from a teacher that did not see that fold's held out rows).
    """
    device = "cuda" if torch.cuda.is_available() else "cpu"
    generator = torch.Generator(device=device)
    generator.manual_seed(options.seed if seed is None else seed)
    folds, outputs = len(masks), Y.shape[-1]
    known = known.copy()
    for group in wn.GROUP_COLUMNS:
        known[:, group] = known[:, group].min(1, keepdims=True)

    means, scales, biases, indices = [], [], [], []
    for mask in masks:
        means.append(X[mask].mean(0))
        scales.append(X[mask].std(0) + 1e-9)
        fold_labels = Y[len(means) - 1] if Y.ndim == 3 else Y
        rate = np.clip((fold_labels[mask] * known[mask]).sum(0) / np.maximum(known[mask].sum(0), 1), 1e-3, 1 - 1e-3)
        bias = np.log(rate / (1 - rate))
        for group in wn.GROUP_COLUMNS:
            bias[group] = np.log(rate[group] / np.clip(1 - rate[group].sum(), 1e-3, 1))
        biases.append(bias)
        indices.append(np.flatnonzero(mask))
    lengths = torch.tensor([len(i) for i in indices], device=device)
    padded = torch.zeros(folds, int(lengths.max()), dtype=torch.long)
    for k, rows in enumerate(indices):
        padded[k, :len(rows)] = torch.from_numpy(rows)
    padded = padded.to(device)

    X_gpu = torch.from_numpy(X.astype(np.float32)).to(device)
    Y_gpu = torch.from_numpy(Y.astype(np.float32)).to(device)
    fold_index = torch.arange(folds, device=device)[:, None]
    known_gpu = torch.from_numpy(known.astype(np.float32)).to(device)
    mean = torch.tensor(np.array(means), dtype=torch.float32, device=device)[:, None, :]
    scale = torch.tensor(np.array(scales), dtype=torch.float32, device=device)[:, None, :]
    group_index, group_real, sigmoid_columns = group_tensors(device)

    sizes = [X.shape[1]] + list(options.hidden_layers)
    weights, bias = [], []
    for inputs, width in zip(sizes, sizes[1:]):
        weights.append((torch.randn(folds, inputs, width, generator=generator, device=device)
                        * math.sqrt(2 / inputs)).requires_grad_())
        bias.append(torch.zeros(folds, 1, width, device=device, requires_grad=True))
    weights.append((torch.randn(folds, sizes[-1], outputs, generator=generator, device=device)
                    * math.sqrt(1 / sizes[-1])).requires_grad_())
    bias.append(torch.tensor(np.array(biases), dtype=torch.float32, device=device)[:, None, :].requires_grad_())
    optimizer = torch.optim.Adam(weights + bias, lr=wn.LEARNING_RATE)

    steps = options.epochs * math.ceil(float(lengths.float().mean()) / wn.BATCH_SIZE)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, steps, eta_min=0.05 * wn.LEARNING_RATE) \
        if options.lr_decay else None
    for _ in range(steps):
        choice = (torch.rand(folds, wn.BATCH_SIZE, generator=generator, device=device) * lengths[:, None]).long()
        rows = torch.gather(padded, 1, choice)
        values = (X_gpu[rows] - mean) / scale
        for w, b in zip(weights[:-1], bias[:-1]):
            values = torch.relu(torch.bmm(values, w) + b)
        logits = torch.bmm(values, weights[-1]) + bias[-1]
        y, k = (Y_gpu[fold_index, rows] if Y.ndim == 3 else Y_gpu[rows]), known_gpu[rows]

        loss = (k[..., sigmoid_columns] * (torch.nn.functional.softplus(logits[..., sigmoid_columns])
                                           - y[..., sigmoid_columns] * logits[..., sigmoid_columns])).sum()
        if len(wn.GROUP_COLUMNS):
            group_logits = logits[..., group_index]
            padded_logits = torch.cat([torch.zeros_like(group_logits[..., :1]), group_logits.masked_fill(~group_real, -1e30)], -1)
            normalizer = torch.logsumexp(padded_logits, -1)
            chosen = (y[..., group_index] * group_logits * group_real).sum(-1)
            loss = loss + (k[..., group_index[:, 0]] * (normalizer - chosen)).sum()
        loss = loss / k.sum().clamp(min=1) * folds
        loss = loss + 0.5 * options.l2_penalty * sum((w ** 2).sum() for w in weights)
        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        optimizer.step()
        if scheduler:
            scheduler.step()

    networks = []
    for f in range(folds):
        layers = [(w[f].detach().cpu().numpy().astype(np.float64), b[f, 0].detach().cpu().numpy().astype(np.float64))
                  for w, b in zip(weights, bias)]
        networks.append(wn.Network(means[f], scales[f], layers))
    return networks
