• Four key improvements

Impr. 1: Fine-grained Parallelism  
![](images/a68b592c8d6029749a9cc501fbd4c6352c31de486fdb1876dfa391dbb3704b38.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
    subgraph Level 1
  A["level i - 1"] --> B["1 thd"]
  B --> C["1 thd"]
  C --> D["1 thd"]
    end
    subgraph Level 2
  E["level i + 1"] --> F["(C + 1)² thds"]
  F --> G["(C + 1)² ends"]
  G --> H["(C + 1)² thds"]
    end
    style Level 1 fill:#f9f,stroke:#333
    style Level 2 fill:#bbf,stroke:#333
```
</details>

Previous work  
Ours

## Impr. 2: New Cut Evaluation Metric

■ Data race in computation of the old metric  
- Data-race-free and effective new metric provably equivalent to previous one

Impr. 3: Dedicated Memory Management  
![](images/7008067f2de70851cc842a4dd58a96abcd431a79f82c0810db8753cf0be9ac53.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
  A[" "] -->|alloc| B[" "]
  B -->|dealloc| C[" "]
  C -->|defrag| D[" "]
  D -->|alloc| E[" "]
    style A fill:#4CAF50,stroke:#388E3C
    style B fill:#4CAF50,stroke:#388E3C
    style C fill:#4CAF50,stroke:#388E3C
    style D fill:#4CAF50,stroke:#388E3C
    style E fill:#4CAF50,stroke:#388E3C
```
</details>

GPU-based Memory Pool for Cuts

## Impr. 4: Fully-parallel Mapping Engine

\- All subroutines in LUT mapping are parallelized