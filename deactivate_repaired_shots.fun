/* Install beside activate_repaired_shots.fun on the MDSip SERVER.
 * Use the SAME connection and tree argument as activation.
 * An omitted argument (or an empty string) selects default_tree_path.
 * The exact previous unset/empty/set path is restored. If someone changed
 * the active path, abort without replacing their setting.
 * Already-open trees are left open and retain their current files until closed.
 */
public fun deactivate_repaired_shots(optional in _treename)
{
  _tree = "";
  if (present(_treename)) {
    if ((kind(_treename) != 14) || (rank(_treename) != 0)) {
      write(*, "Repair deactivation: supply a scalar tree-name string or omit it.");
      abort();
    }
    _tree = translate(trim(adjustl(_treename)),
      "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ");
  }
  if (len(_tree) > 0) {
    if ((len(_tree) > 64) ||
        (verify(_tree, "abcdefghijklmnopqrstuvwxyz0123456789_") >= 0) ||
        (scan(extract(0, 1, _tree), "abcdefghijklmnopqrstuvwxyz") < 0)) {
      write(*, "Repair deactivation: invalid tree name.");
      abort();
    }
  }
  _variable = "default_tree_path";
  if (len(_tree) > 0) _variable = _tree // "_path";
  _state = "_nci_server_repaired_" // _variable;
  if (!if_error(execute("public " // _state // "_active"), 0)) {
    write(*, "Repair deactivation: no repair path is active for " // _variable // ".");
    abort();
  }
  _expected = execute("public " // _state // "_expected");
  if (getenv(_variable) != _expected) {
    write(*, "Repair deactivation: path changed; current settings preserved.");
    abort();
  }
  _notice = "";
  if (if_error(getdbi("NUMBER_OPENED"), 0) > 0) {
    _notice = " WARNING: Trees are already open and keep their current files until closed. Future opens use the restored path.";
    write(*, _notice);
  }
  _was_set = execute("public " // _state // "_set");
  _previous = execute("public " // _state // "_previous");
  _command = _variable;
  if (_was_set) _command = _command // "=" // _previous;
  _status = setenv(_command);
  _translated = "";
  _exists = MdsShr->TranslateLogicalXd(descr(_variable), xd(_translated));
  if (!(_status & 1) || ((_exists & 1) != _was_set) ||
      (getenv(_variable) != _previous)) {
    write(*, "Repair deactivation: failed to restore the server tree path.");
    abort();
  }
  execute("public " // _state // "_active = 0");
  return("Repair view deactivated: " // _variable // " restored to its previous setting." // _notice);
}
