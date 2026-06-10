## Dynamic Task Scheduling – Two Modes

Mode

## Cooperative Mode

![](images/a394d8937bc426b234cf0b0f02c20fc84bb6de0ae4e0f7c62f38522ecc1eebbc.jpg)

GPU handles simulation-friendly pairs level by level; simulation-resistant pairs are pipelined to CPU SAT solvers in parallel.

<table><tr><td>CPU</td><td>idle</td><td>SAT L1</td><td>SAT L2</td><td>SAT L3</td><td>Idle</td></tr><tr><td>GPU</td><td>cut L1</td><td>cut L2</td><td>cut In</td><td>check</td><td>merge</td></tr></table>

## Mode II Competitive Mode

Both engines race on the same candidate pairs; result accepted from whichever finishes first — maximizes utilization when simulation stalls.

![](images/ac50a68008d00f371348ae64b57f34b168d83fe3878af570bac05254deabc2e9.jpg)

<details>
<summary>text_image</summary>

CPU SAT on all candidate pairs idle
GPU cut L1 cut L2 cut Ln check merge
</details>

![](images/ae4dd5bb68d26b8de296f842878ed6db6c8d97f1bd55b8ecc3123f00f29476c4.jpg)

First-to-finish wins

Mode Switching Logic  
![](images/faaa9b85cceaa1a390762c5341a829f455d13c85ec88b3963b83f2166d654099.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
  A["Cooperative (Mode I)"] -->|0 new EQ in this pass| B["Competitive (Mode II)"]
  B -->|New EQ found!| A
```
</details>

System starts in Mode I.

Switches adaptively based on whether the last pass discount