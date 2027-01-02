import { useState, type ReactNode } from "react";
import { ScrollView, Text, View, type LayoutChangeEvent } from "react-native";

import { cn } from "@/lib/cn";

export interface Column<Row> {
  key: string;
  title: string;
  /** Fixed width in px; columns without one share the remaining space. */
  width?: number;
  align?: "left" | "right";
  render: (row: Row) => ReactNode;
}

export interface DataTableProps<Row> {
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  /** Minimum table width; narrower screens scroll horizontally. */
  minWidth?: number;
  empty?: string;
  rowClassName?: (row: Row) => string | undefined;
}

/** A simple, horizontally scrollable table. Cell content may be text or any element. */
export function DataTable<Row>({
  columns,
  rows,
  rowKey,
  minWidth = 560,
  empty = "Nothing here yet.",
  rowClassName,
}: DataTableProps<Row>) {
  // The visible width: inside a horizontal ScrollView nothing constrains the content, so a long
  // cell would otherwise widen its flexible column instead of wrapping. Pinning the table to
  // max(visible width, minWidth) makes flexible columns share what's left and wrap.
  const [visible, setVisible] = useState(0);
  const onLayout = (e: LayoutChangeEvent) => setVisible(Math.floor(e.nativeEvent.layout.width));
  const cellStyle = (c: Column<Row>) =>
    c.width ? { width: c.width } : { flex: 1, minWidth: 80 };
  return (
    <ScrollView horizontal contentContainerStyle={{ flexGrow: 1 }} onLayout={onLayout}>
      <View style={visible > 0 ? { width: Math.max(visible, minWidth) } : { minWidth, flexGrow: 1 }}>
        <View className="flex-row border-b border-slate-200 pb-2">
          {columns.map((c) => (
            <View key={c.key} style={cellStyle(c)} className="px-2">
              <Text
                className={cn(
                  "text-xs font-semibold uppercase tracking-wide text-slate-500",
                  c.align === "right" && "text-right",
                )}
              >
                {c.title}
              </Text>
            </View>
          ))}
        </View>
        {rows.length === 0 ? (
          <Text className="px-2 py-3 text-sm text-slate-500">{empty}</Text>
        ) : (
          rows.map((row) => (
            <View
              key={rowKey(row)}
              className={cn("flex-row items-center border-b border-slate-100 py-2", rowClassName?.(row))}
            >
              {columns.map((c) => {
                const content = c.render(row);
                return (
                  <View key={c.key} style={cellStyle(c)} className={cn("px-2", c.align === "right" && "items-end")}>
                    {typeof content === "string" || typeof content === "number" ? (
                      <Text
                        className={cn("text-sm text-slate-800", c.align === "right" && "text-right")}
                        style={c.align === "right" ? { fontVariant: ["tabular-nums"] } : undefined}
                      >
                        {content}
                      </Text>
                    ) : (
                      content
                    )}
                  </View>
                );
              })}
            </View>
          ))
        )}
      </View>
    </ScrollView>
  );
}
