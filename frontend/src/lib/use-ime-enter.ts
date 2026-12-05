import { useCallback, useEffect, useRef, type KeyboardEvent } from "react";

/** A keydown that commits an IME candidate must not also submit the form.
 *
 * Safari reports `KeyboardEvent.isComposing === false` for that Enter
 * (WebKit bug 165004), so the reliable signal is the composition lifecycle
 * itself. The short hold after `compositionend` covers the order where the
 * browser dispatches `compositionend` before the committing keydown; a later,
 * deliberate Enter still submits. */
const HOLD_AFTER_COMPOSITION_MS = 30;

export function useImeEnterGuard<T extends HTMLElement = HTMLElement>() {
  const composing = useRef(false);
  const recentlyEnded = useRef(false);
  const timer = useRef<number | undefined>(undefined);

  const clearTimer = useCallback(() => {
    if (timer.current !== undefined) {
      window.clearTimeout(timer.current);
      timer.current = undefined;
    }
  }, []);

  const onCompositionStart = useCallback(() => {
    clearTimer();
    composing.current = true;
    recentlyEnded.current = false;
  }, [clearTimer]);

  const onCompositionEnd = useCallback(() => {
    composing.current = false;
    recentlyEnded.current = true;
    clearTimer();
    timer.current = window.setTimeout(() => {
      recentlyEnded.current = false;
      timer.current = undefined;
    }, HOLD_AFTER_COMPOSITION_MS);
  }, [clearTimer]);

  const onBlur = useCallback(() => {
    composing.current = false;
    recentlyEnded.current = false;
    clearTimer();
  }, [clearTimer]);

  const isImeKey = useCallback((event: KeyboardEvent<T>) => {
    const native = event.nativeEvent;
    return composing.current || recentlyEnded.current || native.isComposing || native.keyCode === 229;
  }, []);

  useEffect(() => clearTimer, [clearTimer]);

  return {
    compositionHandlers: { onCompositionStart, onCompositionEnd, onBlur },
    isImeKey,
  };
}
