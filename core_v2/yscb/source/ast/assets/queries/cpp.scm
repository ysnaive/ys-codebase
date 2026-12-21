;; C++ 2.0 symbol, inheritance, call, and include/using query
(class_specifier
  name: [(type_identifier) (template_type)] @symbol.name
  (base_class_clause [(type_identifier) (qualified_identifier) (template_type)] @symbol.base)?
  body: (field_declaration_list)? @symbol.body
) @definition.class

(struct_specifier
  name: [(type_identifier) (template_type)] @symbol.name
  (base_class_clause [(type_identifier) (qualified_identifier) (template_type)] @symbol.base)?
  body: (field_declaration_list)? @symbol.body
) @definition.struct

(enum_specifier
  name: (type_identifier) @symbol.name
  body: (enumerator_list)? @symbol.body
) @definition.enum

(alias_declaration
  name: (type_identifier) @symbol.name
  type: (_)? @symbol.type_expr
) @definition.type_alias

(namespace_definition
  name: [(namespace_identifier) (nested_namespace_specifier)] @symbol.name
  body: (declaration_list)? @symbol.body
) @definition.namespace

(function_definition
  declarator: (function_declarator
    declarator: [(identifier) (field_identifier) (qualified_identifier) (destructor_name)] @symbol.name
    parameters: (parameter_list) @symbol.parameters
  )
  body: (compound_statement)? @symbol.body
) @definition.function

(function_definition
  declarator: [(pointer_declarator
    declarator: (function_declarator
      declarator: [(identifier) (field_identifier) (qualified_identifier) (destructor_name)] @symbol.name
      parameters: (parameter_list) @symbol.parameters
    ))
    (reference_declarator
      (function_declarator
        declarator: [(identifier) (field_identifier) (qualified_identifier) (destructor_name)] @symbol.name
        parameters: (parameter_list) @symbol.parameters
      ))]
  body: (compound_statement)? @symbol.body
) @definition.function

(declaration
  declarator: (function_declarator
    declarator: [(identifier) (qualified_identifier)] @symbol.name
    parameters: (parameter_list) @symbol.parameters
  )
) @definition.function

(declaration
  declarator: [(pointer_declarator
    declarator: (function_declarator
      declarator: [(identifier) (qualified_identifier)] @symbol.name
      parameters: (parameter_list) @symbol.parameters
    ))
    (reference_declarator
      (function_declarator
        declarator: [(identifier) (qualified_identifier)] @symbol.name
        parameters: (parameter_list) @symbol.parameters
      ))]
) @definition.function

(field_declaration
  declarator: (function_declarator
    declarator: [(field_identifier) (destructor_name)] @symbol.name
    parameters: (parameter_list) @symbol.parameters
  )
) @definition.method

(field_declaration
  declarator: [(pointer_declarator
    declarator: (function_declarator
      declarator: [(field_identifier) (destructor_name)] @symbol.name
      parameters: (parameter_list) @symbol.parameters
    ))
    (reference_declarator
      (function_declarator
        declarator: [(field_identifier) (destructor_name)] @symbol.name
        parameters: (parameter_list) @symbol.parameters
      ))]
) @definition.method

(field_declaration
  type: (_)? @symbol.type_expr
  declarator: (field_identifier) @symbol.name
) @definition.field

(preproc_def
  name: (identifier) @symbol.name
) @definition.macro

(preproc_function_def
  name: (identifier) @symbol.name
  parameters: (preproc_params) @symbol.parameters
) @definition.macro

(call_expression
  function: (_) @call.target
) @call.site

(preproc_include) @import.stmt
(using_declaration) @import.stmt
