function selectingText(node) {
  const selection = node.getRootNode().getSelection?.() ?? window.getSelection();
  return selection && !selection.isCollapsed &&
    (node.contains(selection.anchorNode) || node.contains(selection.focusNode));
}

function current({ node, identity }) {
  if (!node.isConnected) return false;
  const next = node.rowIdentity();
  return identity.connection === next.connection &&
    identity.anonymous === next.anonymous && identity.key === next.key;
}

// Pointer state belongs to one row and one pointer. Native button clicks with
// zero detail cover keyboard and assistive activation without replaying taps.
export class RowGestures {
  #active = new Map();
  #pending = new Map();
  #space;

  keyDown(event) {
    if (event.key === 'Enter' && event.repeat) event.preventDefault();
    if (event.key !== ' ') return;
    // The browser would otherwise click whichever row owns this button on
    // release, even when Lit has reused it for a different announcement.
    event.preventDefault();
    if (event.repeat) return;
    const node = event.currentTarget;
    this.#space = { node, identity: node.rowIdentity() };
  }

  checkRows() {
    const press = this.#space;
    if (press && (press.node.getRootNode().activeElement !== press.node || !current(press))) {
      this.#space = undefined;
    }
    for (const [id, active] of this.#active) {
      if (!current(active)) this.#active.delete(id);
    }
    for (const [node, pending] of this.#pending) {
      if (!current(pending)) {
        clearTimeout(pending.timer);
        this.#pending.delete(node);
      }
    }
  }

  blur(event) {
    if (this.#space?.node === event.currentTarget) this.#space = undefined;
  }

  keyUp(event, fire) {
    if (event.key !== ' ') return;
    event.preventDefault();
    this.checkRows();
    const press = this.#space;
    this.#space = undefined;
    if (press?.node === event.currentTarget) fire('tap');
  }

  start(event) {
    if (event.button !== 0 || event.isPrimary === false) return;
    const node = event.currentTarget;
    const identity = node.rowIdentity();
    const time = performance.now();
    const pending = this.#pending.get(node);
    // Reserve the first tap on the second down. A slow release must not
    // dispatch the first action halfway through a double tap or a hold.
    const double = pending && current(pending) && time < pending.deadline;
    if (pending) {
      clearTimeout(pending.timer);
      this.#pending.delete(node);
      if (!double) pending.tap();
    }
    this.#active.set(event.pointerId, {
      node, identity, time, double, x: event.clientX, y: event.clientY,
    });
  }

  cancel(event) {
    this.#active.delete(event.pointerId);
  }

  move(event) {
    const press = this.#active.get(event.pointerId);
    if (!press) return;
    const distance = Math.hypot(event.clientX - press.x, event.clientY - press.y);
    if (distance > 10 || (distance > 1 && selectingText(press.node))) {
      this.cancel(event);
    }
  }

  finish(event, fire) {
    this.move(event);
    const press = this.#active.get(event.pointerId);
    this.cancel(event);
    const node = event.currentTarget;
    if (event.button !== 0 || !press || press.node !== node || !current(press)) return;
    if (performance.now() - press.time >= 500) {
      if (selectingText(node)) return;
      fire('hold');
    } else if (press.double) {
      fire('double_tap');
    } else {
      const deadline = performance.now() + 250;
      const tap = () => {
        if (current(press)) fire('tap');
      };
      const timer = setTimeout(() => {
        this.#pending.delete(node);
        tap();
      }, 250);
      this.#pending.set(node, { node, identity: press.identity, timer, deadline, tap });
    }
  }

  clear() {
    this.#space = undefined;
    this.#active.clear();
    for (const pending of this.#pending.values()) clearTimeout(pending.timer);
    this.#pending.clear();
  }
}
