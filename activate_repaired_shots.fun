/* Install on the MDSip SERVER in /usr/local/cmod/tdi, on its MDS_PATH.
 * Call on the application's existing connection, preferably before opening trees:
 *   activate_repaired_shots("spectroscopy")
 * No argument (or an empty string) selects default_tree_path.
 * This changes the server process environment. The MDSip service MUST give
 * each connection its own process environment; test two connections first.
 * No shot files, database entries, or client filesystem paths are accessed.
 * Already-open trees are left open. Close/reopen affected trees to change
 * which files they use; a warning is included in the returned message.
 */
public fun activate_repaired_shots(optional in _treename)
{
  _tree = "";
  if (present(_treename)) {
    if ((kind(_treename) != 14) || (rank(_treename) != 0)) {
      write(*, "Repair activation: supply a scalar tree-name string or omit it.");
      abort();
    }
    _tree = translate(trim(adjustl(_treename)),
      "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOPQRSTUVWXYZ");
  }
  if (len(_tree) > 0) {
    if ((len(_tree) > 64) ||
        (verify(_tree, "abcdefghijklmnopqrstuvwxyz0123456789_") >= 0) ||
        (scan(extract(0, 1, _tree), "abcdefghijklmnopqrstuvwxyz") < 0)) {
      write(*, "Repair activation: invalid tree name.");
      abort();
    }
  }
  _variable = "default_tree_path";
  if (len(_tree) > 0) _variable = _tree // "_path";
  _state = "_nci_server_repaired_" // _variable;
  _directory = "/cmod/trees/archives/repaired-shots";
  _notice = "";
  if (if_error(getdbi("NUMBER_OPENED"), 0) > 0) {
    _notice = " WARNING: Trees are already open and keep their current files. Close and reopen affected trees to use the repaired path.";
    write(*, _notice);
  }
  _active = if_error(execute("public " // _state // "_active"), 0);
  if (_active) {
    _expected = execute("public " // _state // "_expected");
    if (getenv(_variable) != _expected) {
      write(*, "Repair activation: path changed; current settings preserved.");
      abort();
    }
    return(execute("public " // _state // "_receipt") // _notice);
  }
  _translated = "";
  _existed = MdsShr->TranslateLogicalXd(descr(_variable), xd(_translated));
  _previous = getenv(_variable);
  _fallback = _previous;
  if (len(_fallback) == 0) _fallback = getenv("default_tree_path");
  _expected = _directory;
  if (len(_fallback) > 0) _expected = _expected // ";" // _fallback;
  _receipt = "RECONSTRUCTED SHOT VIEW: " // _variable // "=" // _expected //
    ". Review each shot's DATA_REPAIR logbook entry and repair caveats.";
  /* The validated name is code; every saved value is passed as data via $.
   * Quotes, semicolons and other path contents cannot become TDI code.
   */
  execute("public " // _state // "_set = $", _existed & 1);
  execute("public " // _state // "_previous = $", _previous);
  execute("public " // _state // "_expected = $", _expected);
  execute("public " // _state // "_receipt = $", _receipt);
  _status = setenv(_variable // "=" // _expected);
  if (!(_status & 1) || (getenv(_variable) != _expected)) {
    _restore = _variable;
    if (_existed & 1) _restore = _restore // "=" // _previous;
    setenv(_restore);
    write(*, "Repair activation: failed to set the server tree path.");
    abort();
  }
  execute("public " // _state // "_active = 1");
  return(_receipt // _notice);
}
