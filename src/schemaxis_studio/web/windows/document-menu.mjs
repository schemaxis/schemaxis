// Copyright (C) 2026 David L. F. Gaden.
// File actions shared by tabs: the context menu of an open file.
import {openMenu} from '../shell/dialog.mjs';

export function documentMenu(ctx, instance, anchor) {
  openMenu(anchor, [
    {label: 'Save', icon: 'file', run: () => ctx.call(() => instance.window.save(), {title: 'Could not save'})},
    {label: 'Save as…', icon: 'copy', run: () => ctx.call(() => instance.window.saveAs(), {title: 'Could not save'})},
    {label: 'Close', icon: 'close', run: () => ctx.windows.close(instance.key)},
  ]);
}
