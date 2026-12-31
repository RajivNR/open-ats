/** An account role in the words the workspace uses: `limited` is an employee. */
export const roleWord = (role: string) => (role === "limited" ? "employee" : role.replace(/_/g, " "));
