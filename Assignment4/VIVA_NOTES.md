# Viva Notes (80 marks!) - Roman Urdu / English

Yeh file sirf aap ke liye hai. Viva ma code line-by-line poochi jati hai, is liye neeche sab important sawal aur unke jawab hain.

## 1. Project ek line ma
"Maine ek desktop app banayi hai jo images ka batch **shared RAM** ma rakhti hai, **multiprocessing Pool** se sab CPU cores par process karti hai bina data copy kiye, aur **T1 vs Tp** se speedup aur efficiency measure karti hai."

## 2. Common sawal aur jawab

**Q: GIL kya hai aur aap ne usay kaise bypass kiya?**
GIL (Global Interpreter Lock) ek time par sirf ek thread ko Python bytecode chalane deta hai, is liye threads CPU-bound kaam parallel nahi kar sakte. Maine `multiprocessing.Pool` use kiya jo alag *processes* banata hai; har process ka apna interpreter aur apna GIL hota hai.

**Q: Shared memory zero-copy kyun hai?**
Normal Pool ma data pickle hota hai, pipe se jata hai, worker ma unpickle hota hai (aur result wapas isi tarah). Meri app ma pixels sirf ek baar shared RAM ma likhe jate hain. Workers ko sirf shared block ka **naam** milta hai; woh `SharedMemory(name=...)` se usi physical RAM pages ko apne address space ma map kar lete hain. `np.ndarray(..., buffer=shm.buf)` sirf ek *view* hai, copy nahi.

**Q: Race condition kyun nahi hoti? Lock kahan hai?**
Data ko contiguous chunks `[start, end)` ma baanta hai; har chunk sirf ek worker ke paas jata hai aur woh output ke apne hi slice ma likhta hai. Slices overlap nahi karte, is liye lock ki zaroorat nahi. Input buffer sirf read hota hai.

**Q: `close()` aur `unlink()` ka farq?**
`close()` sirf is process ka mapping band karta hai. `unlink()` shared block ko OS se delete karta hai (sirf creator karta hai). Agar unlink na karein to memory leak hoti hai (Linux par `/dev/shm` ma file reh jati hai).

**Q: map_async kyun use kiya?**
`map_async` tasks pool ki queue ma daal kar foran return karta hai; `.get()` se result wait kiya. Tasks chhote hain (names + indices), data nahi.

**Q: Chunks `p x 4` kyun?**
Agar sirf p chunks hon aur ek core thora slow ho to baaki cores wait karte hain. Zyada chunks hon to jo worker free ho jata hai woh agla chunk utha leta hai (dynamic load balancing).

**Q: Speedup, Efficiency formula?**
`S = T1 / Tp`, `E = S / p`. Ideal ma S = p aur E = 100%.

**Q: Speedup linear kyun nahi hota?**
1. **Amdahl's Law**: `S <= 1 / (f + (1-f)/p)`; serial hissa (dataset fill, dispatch, collect) kabhi parallel nahi hota.
2. Memory bandwidth aur cache sab cores share karte hain.
3. Hyper-threading: 2 logical threads ek physical core share karte hain.
4. Process scheduling / oversubscription overhead.

**Q: Amdahl vs Gustafson?**
Amdahl: problem size fixed, cores barhao -> speedup limit. Gustafson: problem size cores ke sath barhao -> speedup behtar. Meri app ma "blur passes" barha kar workload barhaya jata hai aur efficiency behtar hoti hai.

**Q: T1 fair kaise hai?**
Same code, same dataset, `Pool(1)`. Pool start-up timer se bahar hai (warm-up barrier). BLAS threads ko env vars se 1 par force kiya taake "1 core" waqai 1 core ho.

**Q: Spawn vs fork?**
`spawn` naya clean interpreter start karta hai (Windows ka default; GUI threads ke sath safe). `fork` parent ki copy karta hai (threads ke sath deadlock ho sakta hai). Spawn ki wajah se `if __name__ == "__main__"` zaroori hai.

**Q: Telemetry kaise kaam karti hai?**
`psutil.cpu_percent(percpu=True)` aur `psutil.virtual_memory()` har 500 ms par Tk ke `after()` timer se call hote hain aur progress bars update karte hain.

**Q: GUI freeze kyun nahi hoti?**
Bhaari kaam background thread ma hota hai; results `queue.Queue` se main thread ko jate hain, jo `after(100)` par queue drain karta hai (Tk sirf ek thread se touch hota hai).

**Q: RAM slider kya karta hai?**
Utni RAM ke shared buffers allocate karta hai: images ki tadaad = RAM / (512x512x4 bytes). 0.5 GB = 512 images (>= 500). Free RAM ka 80% se zyada allow nahi.

**Q: Pickle comparison ka natija?**
Pickle wala tareeqa slow hai kyun ke data serialise + copy hota hai (IPC). Zero-copy ma sirf names jate hain.

**Q: Threads vs Processes?**
Threads memory share karte hain lekin GIL ki wajah se CPU-bound ma parallel nahi. Processes memory share nahi karte (isolated), lekin true parallelism milti hai; isi liye shared_memory use kiya taake processes ke beech data bina copy share ho.

**Q: Workload kya hai?**
RGB -> grayscale -> N baar 3x3 box blur -> Sobel edge detection. CPU-bound NumPy kaam.

## 3. Demo ke liye tayyari
1. App chalao, 1-4 GB allocate karo, **Run Full Benchmark** dabao, graphs dikhao.
2. Task Manager / telemetry dikhao ke saare cores busy hain.
3. **Compare Zero-Copy vs Pickle** chala kar farq dikhao.
4. Code ma `shared_engine.py` ke `process_chunk` aur `SharedDataset` ko achi tarah samajh lo.

## 4. Submission se pehle
- Apni machine ke benchmark numbers README ma bharo.
- `screenshots/` ma GUI screenshot, graph aur ek chhota GIF daalo.
- Repo **Public** karo, URL portal par submit karo.
