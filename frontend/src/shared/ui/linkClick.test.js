import { followInApp } from './linkClick';

const click = (extra = {}) => ({ defaultPrevented: false, button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, preventDefault: jest.fn(), ...extra });

it('navigates in place on a plain left click', () => {
  const navigate = jest.fn();
  const event = click();
  followInApp(event, navigate, '/workspace/a/b');
  expect(event.preventDefault).toHaveBeenCalled();
  expect(navigate).toHaveBeenCalledWith('/workspace/a/b');
});

it.each([['metaKey'], ['ctrlKey'], ['shiftKey'], ['altKey']])('leaves a %s click to the browser', (key) => {
  const navigate = jest.fn();
  const event = click({ [key]: true });
  followInApp(event, navigate, '/x');
  expect(event.preventDefault).not.toHaveBeenCalled();
  expect(navigate).not.toHaveBeenCalled();
});

it('leaves a middle click to the browser', () => {
  const navigate = jest.fn();
  followInApp(click({ button: 1 }), navigate, '/x');
  expect(navigate).not.toHaveBeenCalled();
});
