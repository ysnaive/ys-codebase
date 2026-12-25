;; C# 2.0 symbol, base-list, call, and using query
(class_declaration
  name: (identifier) @symbol.name
  (base_list (_) @symbol.base)?
  body: (declaration_list)? @symbol.body
) @definition.class

(interface_declaration
  name: (identifier) @symbol.name
  (base_list (_) @symbol.base)?
  body: (declaration_list)? @symbol.body
) @definition.interface

(struct_declaration
  name: (identifier) @symbol.name
  (base_list (_) @symbol.base)?
  body: (declaration_list)? @symbol.body
) @definition.struct

(record_declaration
  name: (identifier) @symbol.name
  (base_list (_) @symbol.base)?
  body: (declaration_list)? @symbol.body
) @definition.struct

(enum_declaration
  name: (identifier) @symbol.name
  body: (enum_member_declaration_list)? @symbol.body
) @definition.enum

(enum_member_declaration
  name: (identifier) @symbol.name
) @definition.constant

(namespace_declaration
  name: [(identifier) (qualified_name)] @symbol.name
  body: (declaration_list)? @symbol.body
) @definition.namespace

(file_scoped_namespace_declaration
  name: [(identifier) (qualified_name)] @symbol.name
) @definition.namespace

(method_declaration
  name: (identifier) @symbol.name
  parameters: (parameter_list) @symbol.parameters
  returns: (_)? @symbol.return_type
  body: (block)? @symbol.body
) @definition.method

(local_function_statement
  name: (identifier) @symbol.name
  parameters: (parameter_list) @symbol.parameters
  type: (_)? @symbol.return_type
  body: (block)? @symbol.body
) @definition.function

(constructor_declaration
  name: (identifier) @symbol.name
  parameters: (parameter_list) @symbol.parameters
  body: (block)? @symbol.body
) @definition.constructor

(property_declaration
  name: (identifier) @symbol.name
  type: (_)? @symbol.type_expr
) @definition.property

(field_declaration
  (variable_declaration
    type: (_) @symbol.type_expr
    (variable_declarator
      name: (identifier) @symbol.name
    )
  )
) @definition.field

(invocation_expression
  function: (_) @call.target
) @call.site

(using_directive) @import.stmt
