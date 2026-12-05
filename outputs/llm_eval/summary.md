# LLM evaluation (live Gemini calls)

Models (in fallback order): gemini-3.1-flash-lite, gemini-3.6-flash. Calls made: 216 of 216 planned.
Each call is one card through the app's own path (prompt, JSON schema, rule check, one retry, second model, 20 s deadline). Latency in ms. TTFB = first byte of the first request; total = what the app waited, retries included. A failure means the pre-written card was shown.

| Card type | Calls | Failed | Failure rate | TTFB median | TTFB p95 | Total median | Total p95 | JSON valid | 2nd model used | Template ok | Length ok | Answer key ok | Leaks |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| quiz | 54 | 2 | 4 % | 1084 | 1635 | 1786 | 2265 | 52/54 | 0 | 52/52 | 52/52 | 39/52 | 4 |
| flashcard | 54 | 2 | 4 % | 1074 | 2345 | 1284 | 2574 | 52/54 | 0 | 52/52 | 45/52 | - | 1 |
| explanation | 54 | 1 | 2 % | 1092 | 1626 | 1830 | 2447 | 53/54 | 0 | 53/53 | 51/53 | - | 7 |
| break | 54 | 2 | 4 % | 1111 | 1678 | 1320 | 1982 | 52/54 | 0 | 52/52 | 51/52 | - | 0 |

Failure reasons: api_error:ReadTimeout x7

## Possible leaks (check by hand)

- amortised quiz (aggregate_method, repeat 1): immediate Q2 (near copy)
- amortised flashcard (aggregate_method, repeat 1): immediate Q2 (near copy)
- amortised explanation (accounting_method, repeat 1): retention Q4 (answers)
- amortised explanation (potential_method, repeat 1): retention Q4 (answers)
- shortest_paths quiz (bfs_limits, repeat 1): immediate Q2 (near copy)
- shortest_paths quiz (relaxation, repeat 1): immediate Q3 (near copy)
- amortised explanation (accounting_method, repeat 2): retention Q4 (answers)
- amortised explanation (potential_method, repeat 2): retention Q4 (answers)
- hashing explanation (hash_function, repeat 2): immediate Q1 (answers)
- hashing quiz (load_factor, repeat 2): immediate Q1 (answers)
- amortised explanation (potential_method, repeat 3): retention Q4 (answers)
- amortised explanation (growth_factor, repeat 3): immediate Q6 (answers)

## Sample cards for human review (5 per type, spread over readings)

### quiz
- **amortised / worst_case_per_op** (gemini-3.1-flash-lite, 2617 ms)  
  Q: Why does measuring the worst-case cost of a single Multipop operation lead to an inaccurate estimate for the total cost of a long sequence of stack operations?  
  Key: Multipop can only be expensive when preceded by many cheap pushes. These earlier cheap operations effectively subsidize the cost of the expensive, infrequent Multipop calls.
- **hashing / load_factor** (gemini-3.1-flash-lite, 1728 ms)  
  Q: Why does the performance of an open-addressing hash table degrade as its load factor approaches 1, even if the table is not completely full?  
  Key: As the table fills, empty slots become rare, forcing search and insertion operations to perform more probes to find available space or the target key.
- **amortised / accounting_method** (gemini-3.1-flash-lite, 2084 ms)  
  Q: If an operation has a real cost of 1 but is charged 3 under the accounting method, what is the purpose of the 2 extra units collected?  
  Key: The extra units are stored as credit on items in the data structure to fund the real costs of expensive future operations.
- **shortest_paths / bfs_limits** (gemini-3.1-flash-lite, 1495 ms)  
  Q: Why does breadth-first search fail to find the shortest path in a graph where some edges have high weights and others have low weights?  
  Key: BFS assumes that paths with fewer edges are shorter. It chooses paths based on edge count rather than comparing the total sum of edge weights.
- **amortised / growth_factor** (gemini-3.1-flash-lite, 1948 ms)  
  Q: If a dynamic array adds a fixed number of slots instead of doubling, why does the amortised cost per append fail to remain constant?  
  Key: Because the array resizes frequently, the total cost of copying grows quadratically relative to the number of appends, causing the amortised cost per operation to increase alongside the total number of items.

### flashcard
- **amortised / worst_case_per_op** (gemini-3.1-flash-lite, 5087 ms)  
  Front: What does amortised analysis bound for a sequence of operations?  
  Back: It bounds the total cost of the sequence and divides by the number of operations.
- **hashing / linear_probing** (gemini-3.1-flash-lite, 1703 ms)  
  Front: Why must deleted slots use a special tombstone value in linear probing?  
  Back: Emptying a slot causes later searches to stop too early.
- **amortised / dynamic_array** (gemini-3.1-flash-lite, 1498 ms)  
  Front: What happens when a dynamic array buffer is full during an append?  
  Back: It allocates a new buffer twice as large and copies every existing item into it.
- **shortest_paths / weighted_graph** (gemini-3.1-flash-lite, 949 ms)  
  Front: How is the length of a path defined in a weighted graph?  
  Back: It is the sum of the weights of its edges.
- **amortised / potential_method** (gemini-3.1-flash-lite, 985 ms)  
  Front: What is the formula for the potential function Φ in the growing array example?  
  Back: Φ = 2n − m

### explanation
- **amortised / worst_case_per_op** (gemini-3.1-flash-lite, 1718 ms)  
  A stack starts empty. A push costs 1. A multipop of k items removes items at a cost of 1 each. If you push 3 items, then call multipop with k=3, the total cost for 4 operations is 6. This equals 1.5 units per operation. Describing operations by their individual worst case can be too pessimistic. A single expensive operation only happens if many cheap pushes occurred before it. These cheap operations pay for the expensive one. Amortised analysis captures this balance. It bounds the total cost of a sequence of operations. Then it divides that total by the number of operations. This provides a fair average cost per operation.
- **hashing / linear_probing** (gemini-3.1-flash-lite, 7765 ms)  
  With ten total slots, insert 15 into slot 5. Then insert 25 into slot 6 because slot 5 is full. Finally, insert 35 into slot 7 because slots 5 and 6 are full. A search for 35 checks slots 5, 6, and 7 in order. Open addressing stores every record directly in one array slot. It uses no lists. When a hash location is full, it searches for the next available spot. Linear probing is the simplest version of this method. It checks slots in a fixed sequential order. It moves to the next slot by adding one to the current position. It wraps around to the beginning if it hits the end of the array. The search ends when it finds the key or hits an empty slot.
- **amortised / dynamic_array** (gemini-3.1-flash-lite, 1875 ms)  
  Starting with a capacity of 1, appending 8 items forces resizes at sizes 1, 2, and 4. You copy 1, 2, and 4 items respectively, totaling 7 copies. Adding the 8 original writes, the total cost for 8 appends is 15. A dynamic array uses a fixed-size container called a buffer to hold items. Appending an item is cheap if there is empty space. When the buffer is full, the system creates a new buffer twice the current size. It then moves all existing items into this larger space. This process requires copying items and then adding the new one. The cost of copying grows as the number of items increases. Overall, the average cost per append remains constant at less than 3 because rare, expensive copies are spread out over many cheap appends.
- **shortest_paths / weighted_graph** (gemini-3.1-flash-lite, 1183 ms)  
  Travel from A to C with weight 1, then to B with weight 2. This path A to C to B has a total length of 3. A weighted graph is a collection of points joined by lines where each line has a specific number. This number is called a weight. The weight represents a cost, a delay, or a distance. Paths consist of one or more lines between points. The total length of a path is the sum of these weights. It is not the count of lines in the path. A path with more lines might have a smaller total weight. The weight behaves like the total cost of a trip between different locations.
- **amortised / growth_factor** (gemini-3.1-flash-lite, 1551 ms)  
  An array starts with 10 slots. It adds 10 new slots each time it fills. After 10 appends, it copies 10 items. After 20 appends, it copies 20 items. This makes the total cost grow quickly as the array gets larger. Growing a data structure by a set number of slots is inefficient. The total cost of copying items increases as the array grows. This means the cost per operation is not constant. Instead, doubling the size of the array is better. Each copy is paid for by the appends that filled the newly added space. Using a multiplication factor keeps the cost stable. This ensures the total time remains efficient as the array size increases.

### break
- **amortised / worst_case_per_op** (gemini-3.1-flash-lite, 1493 ms)  
  Sitting quietly, looking out a window, or walking allows for a pause in the intake of new information. No phones, messages, reading, or video occur during this time.  
  Anchor: Amortised analysis bounds the total cost of any sequence of operations and divides by the length of the sequence.
- **hashing / load_factor** (gemini-3.1-flash-lite, 1641 ms)  
  Resting away from screens and text prevents the intake of new information during this pause. Quiet activity or looking out of a window allows for a period without new data input.  
  Anchor: The load factor of a hash table is α = n / m, the number of stored records divided by the number of slots.
- **amortised / accounting_method** (gemini-3.1-flash-lite, 1321 ms)  
  Sitting quietly or walking without reading or screens allows a neutral interval before continuing.  
  Anchor: The accounting method assigns each operation a fixed charge that may exceed the actual cost, storing the surplus as credit to pay for future expensive operations.
- **shortest_paths / bfs_limits** (gemini-3.1-flash-lite, 1718 ms)  
  Sitting quietly or walking away from screens allows for a neutral period without information input.  
  Anchor: A long route made of many cheap edges can beat a short route made of a few expensive ones.
- **amortised / growth_factor** (gemini-3.1-flash-lite, 1385 ms)  
  Sitting quietly or walking prevents taking in new information during this pause.  
  Anchor: The guarantee depends on growing the buffer by a factor, not by a fixed amount.
