// Pointer state belongs to one row and one pointer. Native button clicks with
// zero detail cover keyboard and assistive activation without replaying taps.
export class RowGestures {
  #active = new Map();
  #pending = new Map();

  start(event, key) {
    if (event.button !== 0 || event.isPrimary === false) return;
    this.#active.set(event.pointerId, {
      node: event.currentTarget, key, time: performance.now(), x: event.clientX, y: event.clientY,
    });
  }

  cancel(event) {
    this.#active.delete(event.pointerId);
  }

  move(event) {
    const press = this.#active.get(event.pointerId);
    if (press && Math.hypot(event.clientX - press.x, event.clientY - press.y) > 10) {
      this.cancel(event);
    }
  }

  finish(event, key, fire) {
    this.move(event);
    const press = this.#active.get(event.pointerId);
    this.cancel(event);
    const node = event.currentTarget;
    if (event.button !== 0 || !press || press.node !== node || press.key !== key) return;
    const pending = this.#pending.get(node);
    clearTimeout(pending?.timer);
    this.#pending.delete(node);
    if (performance.now() - press.time >= 500) {
      fire('hold');
    } else if (pending?.key === key) {
      fire('double_tap');
    } else {
      const timer = setTimeout(() => {
        this.#pending.delete(node);
        if (node.isConnected && node.dataset.row === key) fire('tap');
      }, 250);
      this.#pending.set(node, { key, timer });
    }
  }

  clear() {
    this.#active.clear();
    for (const pending of this.#pending.values()) clearTimeout(pending.timer);
    this.#pending.clear();
  }
}
