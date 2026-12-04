import React, { useEffect, useId, useRef } from 'react';
import './ConfirmDialog.css';
import Button from '../ui/Button';

const FOCUSABLE_SELECTOR = 'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';

function getFocusableElements(dialog) {
  return [...dialog.querySelectorAll(FOCUSABLE_SELECTOR)]
    .filter((element) => !element.disabled && element.getAttribute('aria-disabled') !== 'true');
}

export default function ConfirmDialog({
  isOpen = false,
  title = 'Confirm action',
  message = '',
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  confirmVariant = 'danger',
  pending = false,
  onConfirm,
  onCancel,
  // Optional "don't ask me again" inline checkbox. When provided, renders a
  // checkbox below the message; callers control checked state + handler.
  checkboxLabel = null,
  checkboxChecked = false,
  onCheckboxChange = null,
}) {
  const titleId = useId();
  const descriptionId = useId();
  const confirmButtonRef = useRef(null);
  const dialogRef = useRef(null);

  // PEM-DS section 4 and 7: a dialog traps focus while open and restores it on close.
  useEffect(() => {
    if (!isOpen) return undefined;
    const onKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!pending) onCancel?.();
        return;
      }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const focusable = getFocusableElements(dialogRef.current);
      if (!focusable.length) {
        event.preventDefault();
        dialogRef.current.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const inside = dialogRef.current.contains(document.activeElement);
      if (event.shiftKey && (document.activeElement === first || !inside)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (document.activeElement === last || !inside)) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [isOpen, onCancel, pending]);

  useEffect(() => {
    if (!isOpen) return undefined;
    const returnTo = document.activeElement;
    const dialog = dialogRef.current;
    const focusable = dialog ? getFocusableElements(dialog) : [];
    (confirmButtonRef.current && !confirmButtonRef.current.disabled
      ? confirmButtonRef.current
      : focusable[0] || dialog)?.focus();
    return () => {
      if (returnTo && typeof returnTo.focus === 'function' && document.contains(returnTo)) returnTo.focus();
    };
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <div
      className="jas-confirm-overlay"
      onClick={(event) => {
        if (event.target === event.currentTarget && !pending) onCancel?.();
      }}
    >
      <div
        ref={dialogRef}
        className="jas-confirm-dialog"
        role="dialog"
        tabIndex="-1"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descriptionId}
      >
        <h3 id={titleId} className="jas-confirm-title">{title}</h3>
        <p id={descriptionId} className="jas-confirm-message">{message}</p>
        {checkboxLabel && (
          <label className="jas-confirm-checkbox">
            <input
              type="checkbox"
              checked={Boolean(checkboxChecked)}
              onChange={(e) => onCheckboxChange?.(e.target.checked)}
              className="jas-confirm-checkbox-input"
            />
            {checkboxLabel}
          </label>
        )}
        <div className="jas-confirm-actions">
          {/* Shared Button; each keeps its color role (cancel quiet, confirm magenta or navy). */}
          <Button variant="quiet" onClick={onCancel} disabled={pending}>
            {cancelLabel}
          </Button>
          <Button
            ref={confirmButtonRef}
            variant={confirmVariant === 'danger' ? 'brand' : 'primary'}
            onClick={onConfirm}
            disabled={pending}
          >
            {pending ? 'Working...' : confirmLabel}
          </Button>
        </div>
      </div>
    </div>
  );
}
