export function seq(...values: number[]): () => number {
  let i = 0;
  return () => values[i++ % values.length] as number;
}

export function flaky(failures: number, make: () => unknown = () => new Error("boom")) {
  const state = { calls: 0 };
  const fn = async (): Promise<number> => {
    state.calls++;
    if (state.calls <= failures) throw make();
    return state.calls;
  };
  return { fn, state };
}

export function deferred<T = void>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

export const tick = () => new Promise<void>((r) => setImmediate(r));
