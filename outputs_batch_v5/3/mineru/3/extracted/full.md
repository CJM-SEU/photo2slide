## Background & Motivation

## AI Hardware Verification Context

①

Deep learning accelerators use mixed-precision MAC: FP16, BF16, FP8, INT8

②

PPA optimization → Wallace trees, custom FPx format

③

JasperGold C2RTL: exhaustive formal equivalence: RTL $\leftrightarrow$ C model

4

Structural heterogeneity → state explosion → inconclusive

## Project Scope — Two MPE Generations

Project 1: FP16/FP8/BF16×INT8, INT16×INT16, INT8×INT8 (4/8-lane)

Project 2: All features at doubled lane count

Total: 17 features; all challenging ones inconclusive before optimization

![](images/e00eded9f7c0cf6b9e437c7b669ef56b950d16fa3448f571553fdce3ca7cbf41.jpg)

## Core Challenge: The Verification Gap

RTL: Wallace trees · custom FPx

C model: clean IEEE 754 step-by-step

→ No automatic equivalence mapping  
→ State space explosion  
→Timeout (>120h)