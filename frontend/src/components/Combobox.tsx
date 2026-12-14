import { useId, useMemo, useRef, useState, type KeyboardEvent, type Ref } from "react";
import { displayText, rankOptions, splitByRanges, type Option } from "../lib/fuzzy";
import { enterPicks } from "../lib/selection";

interface Common {
  options: Option[];
  placeholder?: string;
  autoFocus?: boolean;
  disabled?: boolean;
  inputRef?: Ref<HTMLInputElement>;
  /** Create from the typed text; resolves to the new id. Offered as the last row. */
  onCreate?: (text: string) => Promise<number>;
  /** Text of the create row, e.g. `+ Create "x" in Food`. */
  createLabel?: (text: string) => string;
  onError?: (message: string) => void;
}

type Props = Common &
  (
    | { multi?: false; value: number | null; onChange: (id: number | null) => void }
    | { multi: true; value: number[]; onChange: (ids: number[]) => void }
  );

const CREATE = -1;
const NONE = -2;

/**
 * Payee / category / tag picker (DESIGN.md §5). Prefix match on both levels, ranked by
 * usage, matched part in bold. The `+ Create` row is always last and never auto-selected
 * (reach it with ↓, or ⌘↵). Multi mode: ↵ adds a chip and keeps the input open.
 */
export default function Combobox(props: Props) {
  const { options, placeholder, autoFocus, disabled, inputRef, onCreate, createLabel, onError } = props;
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [moved, setMoved] = useState(false); // highlight moved with ↑↓ since focus
  const listId = useId();
  const busy = useRef(false);

  const selected = props.multi ? props.value : props.value === null ? [] : [props.value];
  const byId = useMemo(() => new Map(options.map((o) => [o.id, o])), [options]);
  const available = props.multi ? options.filter((o) => !selected.includes(o.id)) : options;
  const results = useMemo(() => rankOptions(text, available, 50), [text, available]);
  const exact = options.some((o) => o.label.toLowerCase() === text.trim().toLowerCase());
  const canCreate = !!onCreate && text.trim() !== "" && !exact;
  // The create row is only ever active when the owner moved onto it (never auto-selected).
  const current =
    active === CREATE && canCreate ? CREATE
      : results.length ? Math.min(Math.max(active, 0), results.length - 1)
        : NONE;

  function pick(id: number) {
    if (props.multi) {
      props.onChange([...props.value, id]);
      setText("");
      setActive(0);
    } else {
      props.onChange(id);
      setText("");
      setOpen(false);
    }
  }

  async function create() {
    if (!onCreate || !canCreate || busy.current) return;
    busy.current = true;
    try {
      pick(await onCreate(text.trim()));
    } catch (e) {
      onError?.(e instanceof Error ? e.message : String(e));
    } finally {
      busy.current = false;
    }
  }

  function choose(idx: number) {
    if (idx === CREATE) void create();
    else if (results[idx]) pick(results[idx].option.id);
  }

  function onKeyDown(e: KeyboardEvent<HTMLInputElement>) {
    const k = e.key;
    if (k === "ArrowDown") {
      setOpen(true);
      setMoved(true);
      if (current === CREATE) setActive(CREATE);
      else if (current === NONE || current === results.length - 1) setActive(canCreate ? CREATE : current);
      else setActive(current + 1);
    } else if (k === "ArrowUp") {
      setMoved(true);
      setActive(current === CREATE ? Math.max(results.length - 1, 0) : Math.max(current - 1, 0));
    } else if (k === "Enter" && (e.metaKey || e.ctrlKey)) {
      if (!canCreate) return; // let the form use ⌘↵ (e.g. "Save rule")
      void create();
    } else if (k === "Enter") {
      if (!open) return;
      if (current === CREATE) choose(current);
      else if (enterPicks(text, current, moved)) choose(current);
      else {
        setOpen(false); // nothing chosen: close and let the page handle ↵
        return;
      }
    } else if (k === "Tab") {
      if (open && text.trim() && current >= 0) pick(results[current].option.id);
      setOpen(false);
      return; // let focus move on
    } else if (k === "Escape") {
      if (!open) return;
      setOpen(false);
      setText("");
    } else if (k === "Backspace" && props.multi && text === "" && props.value.length) {
      props.onChange(props.value.slice(0, -1));
    } else {
      return;
    }
    // Handled here: keep page shortcuts (Enter = label, Esc = clear…) from also firing.
    e.preventDefault();
    e.stopPropagation();
  }

  const singleText = !props.multi && props.value !== null ? displayText(byId.get(props.value) ?? { id: 0, label: "?" }) : "";

  return (
    <div className={`combo ${disabled ? "disabled" : ""}`}>
      <div className="combo-field">
        {props.multi &&
          props.value.map((id) => (
            <span key={id} className="tag-chip">
              #{byId.get(id)?.label ?? id}
              <button type="button" tabIndex={-1} aria-label="Remove"
                onClick={() => props.onChange(props.value.filter((v) => v !== id))}>×</button>
            </span>
          ))}
        <input
          ref={inputRef}
          role="combobox"
          aria-expanded={open}
          aria-controls={listId}
          autoFocus={autoFocus}
          disabled={disabled}
          placeholder={open || props.multi ? placeholder : singleText || placeholder}
          value={open ? text : props.multi ? text : singleText}
          onFocus={() => {
            setOpen(true);
            setText("");
            setActive(0);
            setMoved(false);
          }}
          onBlur={() => {
            setOpen(false);
            setText("");
          }}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={onKeyDown}
        />
        {!props.multi && props.value !== null && !disabled && (
          <button type="button" className="combo-clear" tabIndex={-1} aria-label="Clear"
            onMouseDown={(e) => e.preventDefault()} onClick={() => props.onChange(null)}>×</button>
        )}
      </div>
      {open && (
        <div className="combo-list" id={listId} role="listbox" onMouseDown={(e) => e.preventDefault()}>
          {results.map((r, i) => (
            <div key={r.option.id} role="option" aria-selected={i === current}
              className={`combo-row ${i === current ? "active" : ""}`}
              onMouseEnter={() => setActive(i)} onClick={() => choose(i)}>
              <span>
                {splitByRanges(displayText(r.option), r.ranges).map((p, j) =>
                  p.bold ? <b key={j}>{p.text}</b> : <span key={j}>{p.text}</span>,
                )}
              </span>
              <span className="mono muted">{r.option.usage ? r.option.usage : ""}</span>
            </div>
          ))}
          {results.length === 0 && !canCreate && <div className="combo-row muted">No match</div>}
          {canCreate && (
            <div role="option" aria-selected={current === CREATE}
              className={`combo-row create ${current === CREATE ? "active" : ""}`}
              onMouseEnter={() => setActive(CREATE)} onClick={() => void create()}>
              <span>{createLabel ? createLabel(text.trim()) : `+ Create "${text.trim()}"`}</span>
              <span className="kbd">⌘↵</span>
            </div>
          )}
          <div className="combo-foot mono">↑↓ move · ↵ pick · ⇥ pick + next · esc</div>
        </div>
      )}
    </div>
  );
}
