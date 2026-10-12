import { originText, toInput, type Field } from "./fields";

/** One editable field: label, where its value comes from, and the input. */
export function FieldRow({
  field,
  input,
  disabled,
  onChange,
}: {
  field: Field;
  /** The user's text, or undefined when the field is untouched. */
  input: string | undefined;
  disabled: boolean;
  onChange: (input: string) => void;
}) {
  const id = `field-${field.name}`;
  const value = input ?? toInput(field.value);
  const common = { id, className: "input", value, disabled };

  let control;
  if (field.kind === "boolean") {
    control = (
      <select {...common} onChange={(event) => onChange(event.target.value)}>
        {value === "" && <option value="">—</option>}
        <option value="true">Yes</option>
        <option value="false">No</option>
      </select>
    );
  } else if (field.kind === "text") {
    control = <textarea {...common} rows={3} onChange={(event) => onChange(event.target.value)} />;
  } else {
    control = (
      <input
        {...common}
        type="text"
        inputMode={field.kind === "string" ? undefined : "decimal"}
        onChange={(event) => onChange(event.target.value)}
      />
    );
  }

  return (
    <div className={field.kind === "text" ? "field-row full" : "field-row"}>
      <div>
        <label className="lbl" htmlFor={id}>
          {field.label}
        </label>
        <div className="source">{originText(field)}</div>
      </div>
      <div>{control}</div>
    </div>
  );
}
