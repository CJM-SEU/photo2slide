# Dynamic Task Scheduling – Two Modes

## Mode I

## Cooperative Mode

![](images/dc4c867863f37ae01e9ad5131576d32992ffd7cd4fc9b7e212d9a6786a652749.jpg)

GPU handles simulation-friendly pairs level by level; simulation-resistant pairs are pipelined to CPU SAT solvers in parallel.

<table><tr><td>CPU</td><td>idle</td><td>SAT L1</td><td>SAT L2</td><td>SAT L3</td><td>idle</td></tr><tr><td>GPU</td><td>cut L1</td><td>cut L2</td><td>cut Ln</td><td>check</td><td>merge</td></tr></table>

## Mode II

## Competitive Mode

![](images/2755da5b99aca5e4952b10b7f1d224e763dcb6e58469b52d484441d1c49294d4.jpg)

Both engines race on the same candidate pairs; result accepted from whichever finishes first — maximizes utilization when simulation stalls.

<table><tr><td>CPU</td><td colspan="4">SAT on all candidate pairs</td><td>idhe</td></tr><tr><td>GPU</td><td>cut L1</td><td>cut L2</td><td>cut In</td><td>check</td><td>merge</td></tr></table>

![](images/7266a89648c6a1e6b7d6d37bc13a695d302c6b7129ed450cb7ba04300dbecd3b.jpg)

First-to-finish wins

SAT solving

Cut Generation

\- Checking

Status Merge

Idle

Mode Switching Logic  
![](images/38f911c34217a21fbed821a919e684f10977ed418d7ede01f55a026e27f172bc.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
  A["Cooperative (Mode I)"] -->|New EQ found!| B["Competitive (Mode II)"]
  B -->|0 new EQ in this pass| A
```
</details>

System starts in Mode I.

Switches adaptively based

whether the last pass disco

new equivalences.