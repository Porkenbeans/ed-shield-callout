// Keep fast successive preview selections instead of silently dropping the
// second change while the first request is still refreshing the page state.
export function createActionQueue(perform) {
  let tail = Promise.resolve();
  return (...args) => {
    const result = tail.then(() => perform(...args));
    tail = result.catch(() => {});
    return result;
  };
}
