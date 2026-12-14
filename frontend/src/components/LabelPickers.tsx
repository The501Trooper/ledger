import type { Ref } from "react";
import {
  createCategoryFromText, createPayee, createTag, parseCategoryText, useLabelData,
} from "../lib/labelStore";
import Combobox from "./Combobox";

interface Single {
  value: number | null;
  onChange: (id: number | null) => void;
  autoFocus?: boolean;
  disabled?: boolean;
  inputRef?: Ref<HTMLInputElement>;
  onError?: (message: string) => void;
}

export function PayeePicker(p: Single) {
  const labels = useLabelData();
  return (
    <Combobox {...p} options={labels.payeeOptions} placeholder="Payee…" onCreate={createPayee} />
  );
}

export function CategoryPicker(p: Single) {
  const labels = useLabelData();
  return (
    <Combobox
      {...p}
      options={labels.categoryOptions(p.value)}
      placeholder="Category…"
      onCreate={createCategoryFromText}
      createLabel={(text) => {
        const t = parseCategoryText(text, labels.groups);
        return t.groupId === null
          ? `+ Create "${t.name}" (new group · or type Group/Name)`
          : `+ Create "${t.name}" in ${t.groupName}`;
      }}
    />
  );
}

export function TagPicker(p: {
  value: number[];
  onChange: (ids: number[]) => void;
  autoFocus?: boolean;
  disabled?: boolean;
  inputRef?: Ref<HTMLInputElement>;
  onError?: (message: string) => void;
}) {
  const labels = useLabelData();
  return (
    <Combobox {...p} multi options={labels.tagOptions} placeholder="#tag…" onCreate={createTag} />
  );
}
