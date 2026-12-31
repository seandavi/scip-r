 #' An S4 interval
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 Interval#
 setClass("Interval", representation(lo = "numeric", hi = "numeric"))
#^^^^^^^^ reference scip-r . methods . setClass().
#         ^^^^^^^^^^ definition scip-r cran testpkg 0.1.0 Interval#
#                    kind Class
#                    documentation
#                    > setClass("Interval", representation(lo = "numeric", hi = "numeric"))
#                    documentation
#                    > @export
#                     ^^^^^^^^^^^^^^ reference scip-r . base . representation().
#                                                                   ⌃ enclosing_range_end scip-r cran testpkg 0.1.0 Interval#
 
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 width().
 setGeneric("width", function(x) standardGeneric("width"))
#^^^^^^^^^^ reference scip-r . methods . setGeneric().
#           ^^^^^^^ definition scip-r cran testpkg 0.1.0 width().
#                   kind Function
#                   signature_documentation
#                   > width(x)
#                   documentation
#                   > setGeneric("width", function(x) standardGeneric("width"))
#                             ^ definition local 0
#                                ^^^^^^^^^^^^^^^ reference scip-r . base . standardGeneric().
#                                                        ⌃ enclosing_range_end scip-r cran testpkg 0.1.0 width().
 
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 `width,Interval-method`().
 setMethod("width", "Interval", function(x) x@hi - x@lo)
#^^^^^^^^^ reference scip-r . methods . setMethod().
#          ^^^^^^^ definition scip-r cran testpkg 0.1.0 `width,Interval-method`().
#                  kind Method
#                  signature_documentation
#                  > width(x)
#                  documentation
#                  > setMethod("width", "Interval", function(x) x@hi - x@lo)
#                  documentation
#                  > @export
#                  relationship scip-r cran testpkg 0.1.0 width(). implementation
#                                        ^ definition local 1
#                                           ^ reference local 1
#                                                  ^ reference local 1
#                                                      ⌃ enclosing_range_end scip-r cran testpkg 0.1.0 `width,Interval-method`().
 
 #' Print method for zscore results
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 `print.zresult`().
 print.zresult <- function(x, ...) {
#^^^^^^^^^^^^^ definition scip-r cran testpkg 0.1.0 `print.zresult`().
#              kind Function
#              signature_documentation
#              > print.zresult(x, ...)
#              documentation
#              > print.zresult <- function(x, ...) {
#              relationship scip-r . base . print(). implementation
#                          ^ definition local 2
   cat("zresult of length", length(x), "\n")
#  ^^^ reference scip-r . base . cat().
#                           ^^^^^^ reference scip-r . base . length().
#                                  ^ reference local 2
   invisible(x)
#  ^^^^^^^^^ reference scip-r . base . invisible().
#            ^ reference local 2
 }
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 `print.zresult`().
 
 #' A counter
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 Counter.
#⌄ enclosing_range_start scip-r cran testpkg 0.1.0 Counter#
 Counter <- R6Class("Counter",
#^^^^^^^ definition scip-r cran testpkg 0.1.0 Counter.
#        kind Variable
#        documentation
#        > Counter <- R6Class("Counter",
#        documentation
#        > @export
#           ^^^^^^^ reference scip-r . R6 . R6Class().
#                   ^^^^^^^^^ definition scip-r cran testpkg 0.1.0 Counter#
#                             kind Class
#                             documentation
#                             > Counter <- R6Class("Counter",
#                             documentation
#                             > @export
   public = list(
#           ^^^^ reference scip-r . base . list().
#    ⌄ enclosing_range_start scip-r cran testpkg 0.1.0 Counter#n.
     n = 0,
#    ^ definition scip-r cran testpkg 0.1.0 Counter#n.
#      kind Field
#      documentation
#      > n = 0
#      documentation
#      > @export
#        ⌃ enclosing_range_end scip-r cran testpkg 0.1.0 Counter#n.
#    ⌄ enclosing_range_start scip-r cran testpkg 0.1.0 Counter#add().
     add = function(k = 1) {
#    ^^^ definition scip-r cran testpkg 0.1.0 Counter#add().
#        kind Method
#        signature_documentation
#        > add(k = 1)
#        documentation
#        > add = function(k = 1) {
#        documentation
#        > @export
#                   ^ definition local 3
       self$n <- self$n + k
#           ^ reference scip-r cran testpkg 0.1.0 Counter#n.
#                     ^ reference scip-r cran testpkg 0.1.0 Counter#n.
#                         ^ reference local 3
       invisible(self)
#      ^^^^^^^^^ reference scip-r . base . invisible().
     }
#    ⌃ enclosing_range_end scip-r cran testpkg 0.1.0 Counter#add().
   )
 )
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 Counter.
#⌃ enclosing_range_end scip-r cran testpkg 0.1.0 Counter#
 
