# -*- coding: utf-8 -*-
"""Draw the causal graph for review."""
import json
from pathlib import Path
import matplotlib.pyplot as plt
import networkx as nx

ROOT = Path(r'D:\加氢裂化\causalflow_mvp')
graph = json.load(open(ROOT / 'outputs' / 'causal_graph.json', encoding='utf-8'))

G = nx.DiGraph()
roles = {n['tag']: n['role'] for n in graph['nodes']}
names = {n['tag']: n['name'] for n in graph['nodes']}
for n in graph['nodes']:
    G.add_node(n['tag'])
for e in graph['edges']:
    G.add_edge(e['src'], e['dst'], **e)

pos = {
    '2203_FIC_1003.PV': (0.0, 1.0),
    '2203_FT_1004A.PV': (0.0, 0.7),
    '2203_FT_1005A.PV': (0.0, 0.4),
    '2203_PIC_1028A.PV': (0.0, 0.0),
    '2203_FIC_1009.PV': (1.0, 0.75),
    '2203_FT_1040.PV': (1.0, 0.0),
    '2203_TIC_1025.PV': (2.0, 0.9),
    '2203_TIC_1285.PV': (3.0, 0.75),
    '2203_PIC_1023.PV': (3.0, 0.25),
    '2203_LIC_1019B.PV': (4.0, 0.6),
    '2203_LIC_1019B.MV': (5.0, 0.8),
    '2203_FT_1037.PV': (5.0, 0.3),
}

node_colors = {
    'target': '#e2431e',
    'direct_parent': '#2270b8',
    'upstream': '#4caf50',
    'downstream': '#9e9e9e',
    'control_mv': '#f57c00',
}
colors = [node_colors.get(roles[n], '#999999') for n in G.nodes]
edge_styles = []
for u, v, d in G.edges(data=True):
    if d.get('type') == 'control':
        edge_styles.append('dashdot')
    elif d.get('type') == 'downstream':
        edge_styles.append((0, (5, 3)))
    else:
        edge_styles.append('solid')

plt.rcParams['font.sans-serif'] = ['Microsoft YaHei', 'SimHei']
plt.rcParams['axes.unicode_minus'] = False
fig, ax = plt.subplots(figsize=(16, 10), dpi=160)
nx.draw_networkx_nodes(G, pos, node_color=colors, node_size=2600, edgecolors='white', linewidths=1.5, ax=ax)
nx.draw_networkx_labels(G, pos, labels=names, font_size=9.5, font_color='white', font_weight='bold', ax=ax)

for (u, v, d), style in zip(G.edges(data=True), edge_styles):
    color = '#7f8c8d' if d.get('type') in ['downstream', 'control'] else '#34495e'
    width = 1.0 + 7.0 * (d.get('importance') or 0)
    nx.draw_networkx_edges(G, pos, edgelist=[(u, v)], edge_color=color, width=width, arrowsize=22, style=style, ax=ax)
    x = (pos[u][0] + pos[v][0]) / 2
    y = (pos[u][1] + pos[v][1]) / 2 + 0.05
    if d.get('lag_min') is not None:
        ax.text(x, y, f"{d.get('lag_min'):.0f}-{d.get('lag_max'):.0f} min", fontsize=8.5, color='#333333', ha='center', va='center', bbox=dict(facecolor='white', alpha=0.7, edgecolor='none', pad=1.2))

for e in graph['edges']:
    if e.get('importance') is not None and e.get('type') == 'process':
        u, v = e['src'], e['dst']
        x = (pos[u][0] + pos[v][0]) / 2
        y = (pos[u][1] + pos[v][1]) / 2 - 0.07
        ax.text(x, y, f"ΔR²={e['importance']:.3f}", fontsize=7.5, color='#6b7280', ha='center', va='center')

legend_handles = [
    plt.Line2D([0], [0], marker='o', color='w', markerfacecolor=node_colors[r], markersize=12, label=r)
    for r in ['target', 'direct_parent', 'upstream', 'downstream', 'control_mv']
]
legend_handles += [
    plt.Line2D([0], [0], color='#34495e', lw=3, label='工艺因果边'),
    plt.Line2D([0], [0], color='#7f8c8d', lw=2, linestyle=(0, (5, 3)), label='下游结果边'),
    plt.Line2D([0], [0], color='#7f8c8d', lw=2, linestyle='dashdot', label='控制/执行边'),
]
ax.legend(handles=legend_handles, loc='lower left', fontsize=9, frameon=True)
ax.set_title('LIC1019B 因果图流程化 MVP（v0.1.0）', fontsize=16, fontweight='bold', pad=18)
ax.text(0.99, 0.01, '节点颜色=角色；线宽=条件ΔR²；滞后为建议区间', transform=ax.transAxes, ha='right', va='bottom', fontsize=9, color='#666666')
ax.axis('off')
plt.tight_layout()
out = ROOT / 'outputs' / 'causal_graph.png'
plt.savefig(out, bbox_inches='tight', facecolor='white')
print(out)
