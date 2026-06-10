# GPU LUT Mapping

• Four key improvements

Impr. 1: Fine-grained Parallelism  
![](images/a711fcc441341c68be16e161a07b0287be634e06ecd6758d206bcc1ce3e94ce9.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
    subgraph Previous_work["'Previous work'"]
  A1["level i + 1"] --> B1["1 thd"]
  A2["level i"] --> B2["1 thd"]
  A3["level i - 1"] --> B3["1 thd"]
    end
    subgraph Ours["'Ours'"]
  C1["level i + 1"] --> D1["(c + 1)thds"]
  C2["level i"] --> D2["(c + 1)thds"]
  C3["level i - 1"] --> D3["(c + 1)thds"]
    end
  A1 --> B1
  A2 --> B2
  A3 --> B3
    style A1 fill:#f9f,stroke:#333
    style A2 fill:#f9f,stroke:#333
    style A3 fill:#f9f,stroke:#333
    style C1 fill:#ccf,stroke:#333
    style C2 fill:#ccf,stroke:#333
    style C3 fill:#ccf,stroke:#333
```
</details>

## Impr. 2: New Cut Evaluation Metric

■ Data race in computation of the old metric  
- Data-race-free and effective new metric provably equivalent to previous one

Impr. 3: Dedicated Memory Management  
![](images/4f8fdb7e6c8baf56de73c9b3f2d721c999e3b96150ed88ca6f514ec14a2bb784.jpg)

<details>
<summary>flowchart</summary>

```mermaid
graph TD
  A[" "] -->|alloc| B[" "]
  B -->|dealloc| C[" "]
  C -->|defrag| D[" "]
  D -->|alloc| E[" "]
    style A fill:#4CAF50,stroke:#333
    style B fill:#4CAF50,stroke:#333
    style C fill:#4CAF50,stroke:#333
    style D fill:#4CAF50,stroke:#333
    style E fill:#4CAF50,stroke:#333
```
</details>

GPU-based Memory Pool for Cuts

## Impr. 4: Fully-parallel Mapping Engine

\- All subroutines in LUT mapping are parallelized