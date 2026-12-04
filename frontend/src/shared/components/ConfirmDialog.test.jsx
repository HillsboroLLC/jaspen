import React, { useState } from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import ConfirmDialog from './ConfirmDialog';

function Harness() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Delete score</button>
      <ConfirmDialog isOpen={open} title="Delete score entry" confirmLabel="Delete" onConfirm={() => setOpen(false)} onCancel={() => setOpen(false)} />
    </>
  );
}

it('uses the shared Button in each color role', async () => {
  render(<Harness />);
  await userEvent.click(screen.getByRole('button', { name: 'Delete score' }));
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveClass('j-btn', 'j-btn--quiet');
  expect(screen.getByRole('button', { name: 'Delete' })).toHaveClass('j-btn', 'j-btn--brand');
});

it('traps focus inside the dialog and restores it on close', async () => {
  render(<Harness />);
  const opener = screen.getByRole('button', { name: 'Delete score' });
  await userEvent.click(opener);
  expect(screen.getByRole('button', { name: 'Delete' })).toHaveFocus();
  await userEvent.tab();
  expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus();
  await userEvent.tab({ shift: true });
  expect(screen.getByRole('button', { name: 'Delete' })).toHaveFocus();
  await userEvent.keyboard('{Escape}');
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  expect(opener).toHaveFocus();
});

it('keeps focus on the dialog while pending disables every action', async () => {
  render(
    <>
      <button type="button">Outside</button>
      <ConfirmDialog isOpen pending title="Working" onCancel={() => {}} onConfirm={() => {}} />
    </>
  );
  const dialog = screen.getByRole('dialog');
  const outside = screen.getByRole('button', { name: 'Outside' });

  expect(dialog).toHaveFocus();
  outside.focus();
  await userEvent.tab();
  expect(dialog).toHaveFocus();
  outside.focus();
  await userEvent.tab({ shift: true });
  expect(dialog).toHaveFocus();
  expect(outside).not.toHaveFocus();
});
